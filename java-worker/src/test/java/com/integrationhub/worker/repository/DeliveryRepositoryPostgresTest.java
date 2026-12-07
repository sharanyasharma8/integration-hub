package com.integrationhub.worker.repository;

import com.integrationhub.worker.model.ClaimedDelivery;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInstance;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.postgresql.ds.PGSimpleDataSource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.*;

import static org.junit.jupiter.api.Assertions.*;

@TestInstance(TestInstance.Lifecycle.PER_CLASS)
@EnabledIfEnvironmentVariable(named = "JDBC_DATABASE_URL", matches = ".+")
class DeliveryRepositoryPostgresTest {
    private JdbcTemplate jdbc;
    private DeliveryRepository repository;
    private UUID userId;
    private UUID integrationId;
    private UUID webhookId;
    private UUID deliveryId;
    private UUID eventId;
    private final byte[] body = "{\"integration\":\"java-worker-test\"}".getBytes(java.nio.charset.StandardCharsets.UTF_8);

    @BeforeAll
    void connectToPostgres() {
        PGSimpleDataSource dataSource = new PGSimpleDataSource();
        dataSource.setURL(System.getenv("JDBC_DATABASE_URL"));
        dataSource.setUser(System.getenv("JDBC_DATABASE_USER"));
        dataSource.setPassword(System.getenv("JDBC_DATABASE_PASSWORD"));
        this.jdbc = new JdbcTemplate(dataSource);
        TransactionTemplate transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        this.repository = new DeliveryRepository(jdbc, transactions);
        jdbc.queryForObject("SELECT 1", Integer.class);
    }

    @BeforeEach
    void createDelivery() {
        userId = UUID.randomUUID();
        integrationId = UUID.randomUUID();
        webhookId = UUID.randomUUID();
        deliveryId = UUID.randomUUID();
        eventId = UUID.randomUUID();

        jdbc.update(
                "INSERT INTO users (id, email, hashed_password, full_name) VALUES (?, ?, ?, ?)",
                userId, userId + "@java-worker.test", "test-hash", "Java Worker Test");
        jdbc.update(
                "INSERT INTO integrations (id, owner_id, name) VALUES (?, ?, ?)",
                integrationId, userId, "Java worker integration");
        jdbc.update(
                "INSERT INTO webhooks (id, integration_id, target_url, event_type, signing_secret) VALUES (?, ?, ?, ?, ?)",
                webhookId, integrationId, "https://receiver.example.test/hook", "java.test",
                "ihub-fernet:v1:test-fixture");
        jdbc.update("""
                INSERT INTO webhook_deliveries (
                    id, event_id, webhook_id, event_type, payload,
                    payload_body, payload_format_version, status, attempt_number
                )
                VALUES (?, ?, ?, ?, CAST(? AS JSONB), ?, 1, 'pending', 1)
                """,
                deliveryId, eventId, webhookId, "java.test", "{\"integration\":\"java-worker-test\"}", body);
    }

    @AfterEach
    void cleanup() {
        if (userId != null) {
            jdbc.update("DELETE FROM users WHERE id = ?", userId);
        }
    }

    @Test
    void concurrentClaimersReceiveOnlyOneLeaseToken() throws Exception {
        ExecutorService executor = Executors.newFixedThreadPool(8);
        try {
            List<Future<List<ClaimedDelivery>>> futures = new ArrayList<>();
            for (int i = 0; i < 8; i++) {
                futures.add(executor.submit(() -> repository.claimBatch(1, 300)));
            }
            List<ClaimedDelivery> winners = new ArrayList<>();
            for (Future<List<ClaimedDelivery>> future : futures) {
                winners.addAll(future.get(20, TimeUnit.SECONDS));
            }
            assertEquals(1, winners.size());
            assertNotNull(winners.getFirst().leaseToken());
            assertArrayEquals(body, winners.getFirst().payloadBody());
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void staleTokenCannotCompleteAfterAReplacementWorkerClaimsTheRow() {
        ClaimedDelivery first = repository.claimBatch(1, 300).getFirst();
        jdbc.update(
                "UPDATE webhook_deliveries SET lease_expires_at = clock_timestamp() - INTERVAL '1 second' WHERE id = ?",
                deliveryId);

        ClaimedDelivery second = repository.claimBatch(1, 300).getFirst();
        assertNotEquals(first.leaseToken(), second.leaseToken());
        assertFalse(repository.markSuccess(first, 204, "stale", 2));
        assertFalse(repository.markFailure(
                first, "failed", 503, "stale", "former worker lost ownership", 2,
                Instant.now().plusSeconds(30)));
        assertEquals(1L, jdbc.queryForObject(
                "SELECT COUNT(*) FROM webhook_deliveries WHERE webhook_id = ?", Long.class, webhookId));
        assertTrue(repository.markSuccess(second, 204, "accepted", 3));
        assertEquals("success", jdbc.queryForObject(
                "SELECT status FROM webhook_deliveries WHERE id = ?", String.class, deliveryId));
    }

    @Test
    void retryCreationIsAtomicAndPreservesEventAndPayloadIdentity() {
        ClaimedDelivery claimed = repository.claimBatch(1, 300).getFirst();
        Instant retryAt = Instant.now().plusSeconds(15);

        assertTrue(repository.markFailure(
                claimed, "failed", 503, "unavailable", "temporary receiver failure", 9, retryAt));

        assertEquals(2L, jdbc.queryForObject(
                "SELECT COUNT(*) FROM webhook_deliveries WHERE webhook_id = ?", Long.class, webhookId));
        assertEquals(1L, jdbc.queryForObject(
                "SELECT COUNT(DISTINCT event_id) FROM webhook_deliveries WHERE webhook_id = ?", Long.class, webhookId));
        assertEquals("failed", jdbc.queryForObject(
                "SELECT status FROM webhook_deliveries WHERE id = ?", String.class, deliveryId));

        byte[] retryBody = jdbc.queryForObject("""
                SELECT payload_body FROM webhook_deliveries
                WHERE webhook_id = ? AND attempt_number = 2
                """, byte[].class, webhookId);
        UUID retryEventId = jdbc.queryForObject("""
                SELECT event_id FROM webhook_deliveries
                WHERE webhook_id = ? AND attempt_number = 2
                """, UUID.class, webhookId);
        Integer retryVersion = jdbc.queryForObject("""
                SELECT payload_format_version FROM webhook_deliveries
                WHERE webhook_id = ? AND attempt_number = 2
                """, Integer.class, webhookId);
        assertArrayEquals(body, retryBody);
        assertEquals(eventId, retryEventId);
        assertEquals(1, retryVersion);
    }

    @Test
    void claimPreservesLegacyFormatTwoBytesAsOpaquePayload() {
        UUID legacyDeliveryId = UUID.randomUUID();
        UUID legacyEventId = UUID.randomUUID();
        byte[] legacyBody = "{ \"region\" : \"legacy-db-format\" }".getBytes(
                java.nio.charset.StandardCharsets.UTF_8);
        jdbc.update("""
                INSERT INTO webhook_deliveries (
                    id, event_id, webhook_id, event_type, payload,
                    payload_body, payload_format_version, status, attempt_number
                )
                VALUES (?, ?, ?, ?, CAST(? AS JSONB), ?, 2, 'pending', 1)
                """,
                legacyDeliveryId, legacyEventId, webhookId, "java.legacy",
                "{\"region\":\"legacy-db-format\"}", legacyBody);

        List<ClaimedDelivery> claimed = repository.claimBatch(2, 300);
        ClaimedDelivery legacy = claimed.stream()
                .filter(delivery -> legacyDeliveryId.equals(delivery.id()))
                .findFirst()
                .orElseThrow();

        assertEquals(2, legacy.payloadFormatVersion());
        assertArrayEquals(legacyBody, legacy.payloadBody());
        assertEquals(legacyEventId, legacy.eventId());
    }

    @Test
    void javaPollerDoesNotClaimRowsStillMarkedForTheRqTransport() {
        jdbc.update(
                "UPDATE webhook_deliveries SET queue_enqueued_at = clock_timestamp() WHERE id = ?",
                deliveryId);
        assertTrue(repository.claimBatch(1, 300).isEmpty());
    }
}
