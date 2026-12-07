package com.integrationhub.worker.repository;

import com.integrationhub.worker.model.DeliveryRecord;
import com.integrationhub.worker.model.DeliveryStatus;
import com.integrationhub.worker.model.WebhookRecord;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.springframework.dao.EmptyResultDataAccessException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.support.TransactionTemplate;

@Repository
public class DeliveryRepository {
    private static final String CLAIMABLE_PREDICATE = """
            (
                (lease_token IS NULL
                    AND (lease_expires_at IS NULL OR lease_expires_at <= now())
                    AND (processing_started_at IS NULL
                        OR processing_started_at <= now() - (? * interval '1 second')))
                OR
                (lease_token IS NOT NULL
                    AND (lease_expires_at IS NULL OR lease_expires_at <= now()))
            )
            """;

    private final JdbcTemplate jdbc;
    private final TransactionTemplate transactions;

    public DeliveryRepository(JdbcTemplate jdbc, TransactionTemplate transactions) {
        this.jdbc = jdbc;
        this.transactions = transactions;
    }

    public List<UUID> findDueCandidates(int batchSize, int leaseSeconds) {
        String sql = """
                SELECT id
                FROM webhook_deliveries
                WHERE status = 'pending'
                  AND (next_retry_at IS NULL OR next_retry_at <= now())
                  AND
                """ + CLAIMABLE_PREDICATE + """
                ORDER BY created_at
                LIMIT ?
                """;
        return jdbc.query(
                sql,
                (resultSet, rowNumber) -> resultSet.getObject("id", UUID.class),
                leaseSeconds,
                batchSize);
    }

    public UUID claimForProcessing(UUID deliveryId, int leaseSeconds) {
        UUID token = UUID.randomUUID();
        String sql = """
                UPDATE webhook_deliveries
                SET processing_started_at = now(),
                    lease_token = ?,
                    lease_expires_at = now() + (? * interval '1 second')
                WHERE id = ?
                  AND status = 'pending'
                  AND (next_retry_at IS NULL OR next_retry_at <= now())
                  AND
                """ + CLAIMABLE_PREDICATE + """
                RETURNING id
                """;
        try {
            jdbc.queryForObject(
                    sql,
                    (resultSet, rowNumber) -> resultSet.getObject("id", UUID.class),
                    token,
                    leaseSeconds,
                    deliveryId,
                    leaseSeconds);
            return token;
        } catch (EmptyResultDataAccessException exception) {
            return null;
        }
    }

    public DeliveryRecord getDelivery(UUID deliveryId) {
        String sql = """
                SELECT id, event_id, webhook_id, event_type, payload_body,
                       payload_format_version, attempt_number
                FROM webhook_deliveries
                WHERE id = ?
                """;
        try {
            return jdbc.queryForObject(sql, (resultSet, rowNumber) -> new DeliveryRecord(
                    resultSet.getObject("id", UUID.class),
                    resultSet.getObject("event_id", UUID.class),
                    resultSet.getObject("webhook_id", UUID.class),
                    resultSet.getString("event_type"),
                    resultSet.getBytes("payload_body"),
                    resultSet.getInt("payload_format_version"),
                    resultSet.getInt("attempt_number")), deliveryId);
        } catch (EmptyResultDataAccessException exception) {
            return null;
        }
    }

    public WebhookRecord getWebhook(UUID webhookId) {
        String sql = """
                SELECT id, target_url, is_active, signing_secret
                FROM webhooks
                WHERE id = ?
                """;
        try {
            return jdbc.queryForObject(sql, (resultSet, rowNumber) -> new WebhookRecord(
                    resultSet.getObject("id", UUID.class),
                    resultSet.getString("target_url"),
                    resultSet.getBoolean("is_active"),
                    resultSet.getString("signing_secret")), webhookId);
        } catch (EmptyResultDataAccessException exception) {
            return null;
        }
    }

    public boolean markSuccess(
            UUID deliveryId,
            UUID leaseToken,
            int responseStatus,
            String responseBody,
            int durationMs) {
        String sql = """
                UPDATE webhook_deliveries
                SET status = 'success',
                    response_status_code = ?,
                    response_body_snippet = ?,
                    error_message = NULL,
                    duration_ms = ?,
                    delivered_at = now(),
                    next_retry_at = NULL,
                    processing_started_at = NULL,
                    lease_token = NULL,
                    lease_expires_at = NULL
                WHERE id = ?
                  AND status = 'pending'
                  AND lease_token = ?
                """;
        return jdbc.update(sql, responseStatus, responseBody, durationMs, deliveryId, leaseToken) == 1;
    }

    public boolean markTerminal(
            UUID deliveryId,
            UUID leaseToken,
            DeliveryStatus status,
            Integer responseStatus,
            String responseBody,
            String errorMessage,
            Integer durationMs) {
        if (status != DeliveryStatus.FAILED && status != DeliveryStatus.EXHAUSTED) {
            throw new IllegalArgumentException("Terminal webhook status must be failed or exhausted.");
        }
        String sql = """
                UPDATE webhook_deliveries
                SET status = '""" + status.databaseValue() + """
                    ',
                    response_status_code = ?,
                    response_body_snippet = ?,
                    error_message = ?,
                    duration_ms = ?,
                    delivered_at = NULL,
                    next_retry_at = NULL,
                    processing_started_at = NULL,
                    lease_token = NULL,
                    lease_expires_at = NULL
                WHERE id = ?
                  AND status = 'pending'
                  AND lease_token = ?
                """;
        return jdbc.update(sql, responseStatus, responseBody, errorMessage,
                durationMs, deliveryId, leaseToken) == 1;
    }

    public boolean markFailureAndScheduleRetry(
            DeliveryRecord delivery,
            UUID leaseToken,
            Integer responseStatus,
            String responseBody,
            String errorMessage,
            int durationMs,
            Instant nextRetryAt) {
        return Boolean.TRUE.equals(transactions.execute(transactionStatus -> {
            int updated = jdbc.update("""
                    UPDATE webhook_deliveries
                    SET status = 'failed',
                        response_status_code = ?,
                        response_body_snippet = ?,
                        error_message = ?,
                        duration_ms = ?,
                        delivered_at = NULL,
                        next_retry_at = ?,
                        processing_started_at = NULL,
                        lease_token = NULL,
                        lease_expires_at = NULL
                    WHERE id = ?
                      AND status = 'pending'
                      AND lease_token = ?
                    """,
                    responseStatus,
                    responseBody,
                    errorMessage,
                    durationMs,
                    Timestamp.from(nextRetryAt),
                    delivery.id(),
                    leaseToken);
            if (updated == 0) {
                return false;
            }
            int inserted = jdbc.update("""
                    INSERT INTO webhook_deliveries (
                        id, event_id, webhook_id, event_type, payload,
                        payload_body, payload_format_version, status,
                        attempt_number, created_at, next_retry_at
                    )
                    SELECT ?, event_id, webhook_id, event_type, payload,
                           payload_body, payload_format_version, 'pending',
                           ?, now(), ?
                    FROM webhook_deliveries
                    WHERE id = ?
                    """,
                    UUID.randomUUID(),
                    delivery.attemptNumber() + 1,
                    Timestamp.from(nextRetryAt),
                    delivery.id());
            if (inserted != 1) {
                throw new IllegalStateException("Fenced retry update succeeded but retry row was not inserted.");
            }
            return true;
        }));
    }

    public boolean releaseClaim(UUID deliveryId, UUID leaseToken) {
        return jdbc.update("""
                UPDATE webhook_deliveries
                SET processing_started_at = NULL,
                    lease_token = NULL,
                    lease_expires_at = NULL
                WHERE id = ?
                  AND status = 'pending'
                  AND lease_token = ?
                """, deliveryId, leaseToken) == 1;
    }
}
