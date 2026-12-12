# Java delivery worker

## Status and operating mode

The Spring Boot worker is an optional, separate execution engine. It is **disabled by default** with `JAVA_WORKER_ENABLED=false`. The deployed Render Blueprint continues to run the existing Python + RQ worker. No automatic worker cutover or production deployment is part of this change.

The Java worker polls PostgreSQL directly. It does not consume Redis/RQ jobs. It shares the webhook delivery schema and lease-token fencing protocol with Python, and leaves Alembic as the only schema-migration owner.

## Build and test

Requirements: Java 21 and Maven 3.9+.

```bash
cd java-worker
mvn --batch-mode verify
docker build -t integrationhub-java-worker -f Dockerfile .
```

The Maven tests read the HMAC, AES-GCM and Fernet fixtures from `../contracts/fixtures`. The CI workflow runs them using Temurin 21 and builds the standalone runtime image.

## Configuration

The worker reads the same connection and delivery controls as the Python service:

- `DATABASE_URL`: PostgreSQL URI from Render or local Compose.
- `ENVIRONMENT`: production enables HTTPS-only targets and rejects unencrypted signing secrets.
- `WEBHOOK_ENCRYPTION_KEY` and `WEBHOOK_ENCRYPTION_KEY_PREVIOUS`: the current and previous Fernet keys. The previous-key value uses the same JSON string-array representation as the Python service.
- `WEBHOOK_AES256_GCM_KEYS`: optional semicolon-separated `key-id=base64-key` entries for explicitly versioned AES-GCM envelopes. Each key must decode to exactly 32 bytes.
- `WEBHOOK_PROCESSING_LEASE_SECONDS`: 300 seconds by default, minimum 120 seconds.
- `WEBHOOK_DELIVERY_TIMEOUT_SECONDS`: maximum 60 seconds.
- `WEBHOOK_RESPONSE_BODY_MAX_BYTES`: bounded response-body capture.
- `WEBHOOK_MAX_RETRY_ATTEMPTS`, `WEBHOOK_RETRY_BASE_DELAY_SECONDS`, `WEBHOOK_RETRY_MAX_DELAY_SECONDS`: retry policy.
- `JAVA_WORKER_ENABLED`: must be explicitly set to `true` before the scheduler claims work.
- `JAVA_WORKER_POLL_INTERVAL_MS` and `JAVA_WORKER_BATCH_SIZE`: polling controls.

The Python API now supports the same dual-read envelope contract: Fernet and AES-GCM are selected by explicit version prefix, and AES-GCM uses the webhook UUID as authenticated additional data. Python still defaults to Fernet writes (WEBHOOK_SECRET_ENCRYPTION_FORMAT=fernet). AES-GCM writes require WEBHOOK_SECRET_ENCRYPTION_FORMAT=aes256gcm, WEBHOOK_AES256_GCM_ACTIVE_KEY_ID, and WEBHOOK_AES256_GCM_KEYS. Keep Fernet active/previous keys configured while any Fernet rows may exist. The Java worker only decrypts these stored envelopes; it does not create or rotate them. Run the Python rotation utility in dry-run mode before applying a batch conversion, then verify receiver deliveries in staging before making a production write-format decision.

## Delivery guarantees and security boundaries

- Claims are a single PostgreSQL transaction using `FOR UPDATE SKIP LOCKED` and a new UUID lease token per row.
- The claim transaction commits before DNS resolution and HTTP.
- Success/failure writes compare delivery ID, `pending` status and exact lease token.
- Retry intent creation is atomic with the lease-fenced failed-attempt update and copies the same event ID, payload bytes and format version.
- Only payload formats 1 and 2 are accepted. The stored `payload_body` bytes are signed and transmitted unchanged.
- HMAC-SHA256 is calculated over those exact bytes.
- Fernet secrets are authenticated before AES-CBC decryption; configured previous keys are tried only after the active key.
- AES-GCM uses a fresh 96-bit nonce, a 128-bit tag and webhook-ID-bound additional authenticated data.
- Every DNS A/AAAA answer must be globally routable. The Apache HTTP client's DNS resolver returns only the validated address list, while the original URI hostname remains the HTTP authority and TLS hostname. Redirects and automatic HTTP retries are disabled.
- Delivery remains at-least-once, not exactly-once. Receivers must deduplicate on `X-IntegrationHub-Event-ID`.

## Safe cutover from Python/RQ

Do not run Python delivery consumers and the Java poller concurrently as separate worker families. Both use the same lease guard, but the RQ dispatcher marks rows as queue-enqueued and the Java poller deliberately selects only rows with `queue_enqueued_at IS NULL`.

Use a controlled staging cutover first. Replace the 300-second interval below if the configured lease duration differs; it mirrors the Python dispatcher's recovery rule for both current token leases and older timestamp-only leases:

1. Apply and verify all Alembic migrations using the API's pre-deploy command. The Java worker never runs schema migrations.
2. Stop the Python worker service and confirm no RQ delivery jobs are executing. Keep the API online; it continues writing pending rows to PostgreSQL.
3. Wait for any in-flight leases to finish or expire. Do not clear a lease token while its worker may still be active.
4. Inspect pending queue markers. Only after the old dispatcher/worker is stopped, clear markers for pending rows that are not protected by an active lease:

   ```sql
   UPDATE webhook_deliveries
   SET queue_enqueued_at = NULL
   WHERE status = 'pending'
     AND queue_enqueued_at IS NOT NULL
     AND queue_enqueued_at < clock_timestamp() - INTERVAL '300 seconds'
     AND (
       (
         lease_token IS NULL
         AND (
           processing_started_at IS NULL
           OR processing_started_at < clock_timestamp() - INTERVAL '300 seconds'
         )
       )
       OR (
         lease_token IS NOT NULL
         AND (lease_expires_at IS NULL OR lease_expires_at <= clock_timestamp())
       )
     );
   ```

5. Start the Java worker with the same database and webhook-encryption key settings, with `JAVA_WORKER_ENABLED=true`. Verify it drains pending work and records delivery attempts.
6. Exercise a controlled HTTPS receiver that returns 2xx, 429 and 5xx. Check byte-identical HMAC, stable event IDs and atomic retry rows.
7. Roll back by stopping the Java worker before restarting Python/RQ consumers. Python's outbox dispatcher will enqueue unmarked pending rows again.

The worker cutover is an operator action, not a deployment side effect. The Render Blueprint continues to target Python until the Java worker has passed staging verification and a separate rollout change is approved.
