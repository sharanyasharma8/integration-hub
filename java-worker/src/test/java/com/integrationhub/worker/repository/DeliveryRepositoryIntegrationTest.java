package com.integrationhub.worker.repository;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.integrationhub.worker.model.DeliveryRecord;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;

@SpringBootTest(properties = {
        "worker.enabled=false",
        "worker.environment=development",
        "worker.secret.active-fernet=",
        "worker.secret.previous-fernet=[]",
        "worker.secret.aes-gcm-keys={}"
})
class DeliveryRepositoryIntegrationTest {
    @Autowired
    private JdbcTemplate jdbc;

    @Autowired
    private DeliveryRepository repository;

    @BeforeEach
    void createIsolatedDeliveryTable() {
        jdbc.execute("DROP TABLE IF EXISTS webhook_deliveries");
        jdbc.execute("""
                CREATE TABLE webhook_deliveries (
                    id UUID PRIMARY KEY,
                    event_id UUID NOT NULL,
                    webhook_id UUID NOT NULL,
                    event_type VARCHAR(255) NOT NULL,
                    payload JSONB NOT NULL,
                    payload_body BYTEA NOT NULL,
                    payload_format_version SMALLINT NOT NULL,
                    status VARCHAR(32) NOT NULL DEFAULT 'pending',
                    attempt_number INTEGER NOT NULL DEFAULT 1,
                    response_status_code INTEGER,
                    response_body_snippet TEXT,
                    error_message TEXT,
                    duration_ms INTEGER,
                    queue_enqueued_at TIMESTAMPTZ,
                    processing_started_at TIMESTAMPTZ,
                    lease_token UUID,
                    lease_expires_at TIMESTAMPTZ,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    delivered_at TIMESTAMPTZ,
                    next_retry_at TIMESTAMPTZ,
                    idempotency_key VARCHAR(255)
                )
                """);
    }

    @Test
    void simultaneousWorkersCannotClaimTheSameAttempt() throws Exception {
        UUID deliveryId = insertPendingDelivery();
        ExecutorService executor = Executors.newFixedThreadPool(8);
        try {
            List<Callable<UUID>> claimers = new ArrayList<>();
            for (int index = 0; index < 8; index++) {
                claimers.add(() -> repository.claimForProcessing(deliveryId, 300));
            }
            List<Future<UUID>> futures = executor.invokeAll(claimers);
            List<UUID> successful = new ArrayList<>();
            for (Future<UUID> future : futures) {
                UUID token = future.get();
                if (token != null) {
                    successful.add(token);
                }
            }

            assertEquals(1, successful.size());
            assertNotNull(jdbc.queryForObject(
                    "SELECT lease_token FROM webhook_deliveries WHERE id = ?",
                    UUID.class,
                    deliveryId));
            assertEquals(successful.getFirst(), jdbc.queryForObject(
                    "SELECT lease_token FROM webhook_deliveries WHERE id = ?",
                    UUID.class,
                    deliveryId));
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void expiredLeaseTakeoverFencesTheFormerWorker() {
        UUID deliveryId = insertPendingDelivery();
        UUID firstToken = repository.claimForProcessing(deliveryId, 300);
        assertNotNull(firstToken);

        jdbc.update(
                "UPDATE webhook_deliveries SET lease_expires_at = now() - interval '1 second' WHERE id = ?",
                deliveryId);

        UUID secondToken = repository.claimForProcessing(deliveryId, 300);
        assertNotNull(secondToken);
        assertNotEquals(firstToken, secondToken);

        assertFalse(repository.markSuccess(deliveryId, firstToken, 204, "stale", 1));
        assertTrue(repository.markSuccess(deliveryId, secondToken, 204, "accepted", 10));

        assertEquals("success", jdbc.queryForObject(
                "SELECT status FROM webhook_deliveries WHERE id = ?",
                String.class,
                deliveryId));
        assertEquals("accepted", jdbc.queryForObject(
                "SELECT response_body_snippet FROM webhook_deliveries WHERE id = ?",
                String.class,
                deliveryId));
        assertNull(jdbc.queryForObject(
                "SELECT lease_token FROM webhook_deliveries WHERE id = ?",
                UUID.class,
                deliveryId));
    }

    @Test
    void fencedFailureAndRetryPreserveEventIdentityAndExactPayloadBytes() {
        UUID deliveryId = insertPendingDelivery();
        UUID leaseToken = repository.claimForProcessing(deliveryId, 300);
        DeliveryRecord delivery = repository.getDelivery(deliveryId);
        assertNotNull(leaseToken);
        assertNotNull(delivery);

        Instant nextRetryAt = Instant.now().plusSeconds(30);
        assertTrue(repository.markFailureAndScheduleRetry(
                delivery,
                leaseToken,
                503,
                "temporarily unavailable",
                "receiver returned 503",
                12,
                nextRetryAt));

        List<DeliveryRow> rows = jdbc.query("""
                SELECT event_id, payload_body, payload_format_version,
                       status, attempt_number, next_retry_at
                FROM webhook_deliveries
                WHERE webhook_id = ?
                ORDER BY attempt_number
                """,
                (resultSet, rowNumber) -> new DeliveryRow(
                        resultSet.getObject("event_id", UUID.class),
                        resultSet.getBytes("payload_body"),
                        resultSet.getInt("payload_format_version"),
                        resultSet.getString("status"),
                        resultSet.getInt("attempt_number"),
                        resultSet.getTimestamp("next_retry_at").toInstant()),
                delivery.webhookId());

        assertEquals(2, rows.size());
        DeliveryRow original = rows.getFirst();
        DeliveryRow retry = rows.getLast();
        assertEquals(original.eventId(), retry.eventId());
        assertEquals(new String(original.payloadBody()), new String(retry.payloadBody()));
        assertEquals(original.payloadFormatVersion(), retry.payloadFormatVersion());
        assertEquals("failed", original.status());
        assertEquals("pending", retry.status());
        assertEquals(1, original.attemptNumber());
        assertEquals(2, retry.attemptNumber());
        assertTrue(retry.nextRetryAt().isAfter(Instant.now()));
    }

    @Test
    void staleWorkerCannotCreateASecondRetryAfterTakeover() {
        UUID deliveryId = insertPendingDelivery();
        UUID firstToken = repository.claimForProcessing(deliveryId, 300);
        DeliveryRecord delivery = repository.getDelivery(deliveryId);
        assertNotNull(firstToken);
        assertNotNull(delivery);

        jdbc.update(
                "UPDATE webhook_deliveries SET lease_expires_at = now() - interval '1 second' WHERE id = ?",
                deliveryId);
        UUID secondToken = repository.claimForProcessing(deliveryId, 300);
        assertNotNull(secondToken);
        assertNotEquals(firstToken, secondToken);

        assertFalse(repository.markFailureAndScheduleRetry(
                delivery,
                firstToken,
                503,
                "late failure",
                "stale worker",
                1,
                Instant.now().plusSeconds(20)));

        assertEquals(1, jdbc.queryForObject(
                "SELECT count(*) FROM webhook_deliveries WHERE webhook_id = ?",
                Integer.class,
                delivery.webhookId()));
        assertEquals(secondToken, jdbc.queryForObject(
                "SELECT lease_token FROM webhook_deliveries WHERE id = ?",
                UUID.class,
                deliveryId));
    }

    private UUID insertPendingDelivery() {
        UUID id = UUID.randomUUID();
        UUID eventId = UUID.randomUUID();
        UUID webhookId = UUID.randomUUID();
        byte[] payloadBody = "{\"amount\":7,\"event\":\"invoice.paid\"}".getBytes();
        jdbc.update("""
                INSERT INTO webhook_deliveries (
                    id, event_id, webhook_id, event_type, payload,
                    payload_body, payload_format_version, status, attempt_number
                )
                VALUES (?, ?, ?, ?, CAST(? AS JSONB), ?, 1, 'pending', 1)
                """,
                id,
                eventId,
                webhookId,
                "invoice.paid",
                "{\"amount\":7,\"event\":\"invoice.paid\"}",
                payloadBody);
        return id;
    }

    private record DeliveryRow(
            UUID eventId,
            byte[] payloadBody,
            int payloadFormatVersion,
            String status,
            int attemptNumber,
            Instant nextRetryAt) {
    }
}
