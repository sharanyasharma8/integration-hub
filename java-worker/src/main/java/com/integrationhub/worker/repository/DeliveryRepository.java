package com.integrationhub.worker.repository;

import com.integrationhub.worker.model.ClaimedDelivery;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.support.TransactionTemplate;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Instant;
import java.util.Set;
import java.util.List;
import java.util.UUID;

@Repository
public class DeliveryRepository {
    private static final String CLAIM_SQL = """
            WITH candidates AS (
                SELECT d.id
                FROM webhook_deliveries d
                WHERE d.status = 'pending'
                  AND d.queue_enqueued_at IS NULL
                  AND (d.next_retry_at IS NULL OR d.next_retry_at <= clock_timestamp())
                  AND (
                    (
                      d.lease_token IS NULL
                      AND (d.lease_expires_at IS NULL OR d.lease_expires_at <= clock_timestamp())
                      AND (
                        d.processing_started_at IS NULL
                        OR d.processing_started_at <= clock_timestamp() - (? * INTERVAL '1 second')
                      )
                    )
                    OR (
                      d.lease_token IS NOT NULL
                      AND (d.lease_expires_at IS NULL OR d.lease_expires_at <= clock_timestamp())
                    )
                  )
                ORDER BY d.created_at, d.id
                LIMIT ?
                FOR UPDATE SKIP LOCKED
            ),
            claimed AS (
                UPDATE webhook_deliveries d
                SET processing_started_at = clock_timestamp(),
                    lease_token = gen_random_uuid(),
                    lease_expires_at = clock_timestamp() + (? * INTERVAL '1 second')
                FROM candidates c
                WHERE d.id = c.id
                RETURNING d.id, d.lease_token
            )
            SELECT d.id, d.event_id, d.webhook_id, d.event_type, d.payload_body,
                   d.payload_format_version, d.attempt_number, c.lease_token,
                   w.target_url, w.signing_secret, w.is_active
            FROM claimed c
            JOIN webhook_deliveries d ON d.id = c.id
            JOIN webhooks w ON w.id = d.webhook_id
            ORDER BY d.created_at, d.id
            """;

    private final JdbcTemplate jdbc;
    private final TransactionTemplate transactions;

    public DeliveryRepository(JdbcTemplate jdbc, TransactionTemplate transactions) {
        this.jdbc = jdbc;
        this.transactions = transactions;
    }

    public List<ClaimedDelivery> claimBatch(int batchSize, int leaseSeconds) {
        return transactions.execute(status -> jdbc.query(
                CLAIM_SQL,
                DeliveryRepository::mapClaim,
                leaseSeconds,
                batchSize,
                leaseSeconds
        ));
    }

    public boolean markSuccess(
            ClaimedDelivery delivery,
            int responseCode,
            String responseSnippet,
            int durationMs) {
        Integer updated = jdbc.update("""
                UPDATE webhook_deliveries
                SET status = 'success',
                    response_status_code = ?,
                    response_body_snippet = ?,
                    error_message = NULL,
                    duration_ms = ?,
                    delivered_at = clock_timestamp(),
                    next_retry_at = NULL,
                    processing_started_at = NULL,
                    lease_token = NULL,
                    lease_expires_at = NULL
                WHERE id = ? AND status = 'pending' AND lease_token = ?
                """,
                responseCode, responseSnippet, durationMs, delivery.id(), delivery.leaseToken());
        return updated == 1;
    }

    public boolean markFailure(
            ClaimedDelivery delivery,
            String status,
            Integer responseCode,
            String responseSnippet,
            String errorMessage,
            int durationMs,
            Instant nextRetryAt) {
        if (!Set.of("failed", "exhausted").contains(status)) {
            throw new IllegalArgumentException("Unsupported webhook delivery failure status.");
        }
        if (nextRetryAt != null && !"failed".equals(status)) {
            throw new IllegalArgumentException("Only failed deliveries may create a retry intent.");
        }
        return Boolean.TRUE.equals(transactions.execute(transactionStatus -> {
            int updated = jdbc.update("""
                    UPDATE webhook_deliveries
                    SET status = CAST(? AS delivery_status),
                        response_status_code = ?,
                        response_body_snippet = ?,
                        error_message = ?,
                        duration_ms = ?,
                        delivered_at = NULL,
                        next_retry_at = ?,
                        processing_started_at = NULL,
                        lease_token = NULL,
                        lease_expires_at = NULL
                    WHERE id = ? AND status = 'pending' AND lease_token = ?
                    """,
                    status, responseCode, responseSnippet, errorMessage, durationMs,
                    nextRetryAt == null ? null : java.sql.Timestamp.from(nextRetryAt),
                    delivery.id(), delivery.leaseToken());
            if (updated != 1) {
                return false;
            }
            if (nextRetryAt != null) {
                int inserted = jdbc.update("""
                        INSERT INTO webhook_deliveries (
                            id, event_id, webhook_id, event_type, payload,
                            payload_body, payload_format_version, status,
                            attempt_number, next_retry_at
                        )
                        SELECT gen_random_uuid(), event_id, webhook_id, event_type, payload,
                               payload_body, payload_format_version, 'pending',
                               attempt_number + 1, ?
                        FROM webhook_deliveries
                        WHERE id = ?
                        """,
                        java.sql.Timestamp.from(nextRetryAt), delivery.id());
                if (inserted != 1) {
                    throw new IllegalStateException("Retry intent could not be persisted.");
                }
            }
            return true;
        }));
    }

    private static ClaimedDelivery mapClaim(ResultSet rs, int rowNumber) throws SQLException {
        return new ClaimedDelivery(
                rs.getObject("id", UUID.class),
                rs.getObject("event_id", UUID.class),
                rs.getObject("webhook_id", UUID.class),
                rs.getString("event_type"),
                rs.getBytes("payload_body"),
                rs.getInt("payload_format_version"),
                rs.getInt("attempt_number"),
                rs.getObject("lease_token", UUID.class),
                rs.getString("target_url"),
                rs.getString("signing_secret"),
                rs.getBoolean("is_active")
        );
    }
}
