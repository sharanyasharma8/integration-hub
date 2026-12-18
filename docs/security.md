# Security and threat model

This document distinguishes controls implemented in the repository from residual risks that require operational controls.

## Credentials and identity

- Passwords are hashed with bcrypt. Request schemas reject password inputs over bcrypt's 72-byte input limit rather than silently truncating them.
- Access JWTs are short-lived. Refresh JWTs contain a random JTI whose SHA-256 hash is persisted; refresh requests lock the token row before revoking and replacing it.
- API keys are random high-entropy credentials. Only SHA-256 hashes and short identifying prefixes are stored; raw keys are returned only on creation/rotation.
- Webhook signing secrets are encrypted before insertion. Fernet remains the default write format; explicit configuration enables versioned AES-256-GCM writes. Python and Java read both envelope versions. AES-GCM ciphertext is authenticated with the owning webhook UUID as AAD. Retain every Fernet key and AES key ID needed by stored rows until inventory and verified re-encryption prove it can be retired.

## Webhook secret rotation

### Fernet key rotation

1. Generate a new key: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
2. Set the new key as `WEBHOOK_ENCRYPTION_KEY` and add the former active key to `WEBHOOK_ENCRYPTION_KEY_PREVIOUS` (JSON list).
3. Restart API and worker with both keys configured.
4. Run `python -m app.utils.rotate_webhook_secrets` without `--apply` to verify rows; then use `--apply` to re-encrypt and verify rows in batches.
5. Verify webhook deliveries before removing an old key. Keep every key needed by rows not yet converted.

### AES-GCM migration and key rotation

1. Generate a 32-byte key and encode it as Base64: `python -c "import base64,secrets; print(base64.b64encode(secrets.token_bytes(32)).decode())"`.
2. Configure `WEBHOOK_AES256_GCM_ACTIVE_KEY_ID` and `WEBHOOK_AES256_GCM_KEYS` using semicolon-separated `key-id=base64-key` entries. Keep Fernet active/previous keys configured throughout the overlap.
3. Run the rotation command without `--apply` to verify existing envelopes are readable. In staging, set `WEBHOOK_SECRET_ENCRYPTION_FORMAT=aes256gcm` and verify new registrations and deliveries through Python and Java.
4. After staging passes, explicitly approve the production write-format change. Run the rotation command with `--apply` to convert existing rows. The tool verifies each converted secret before committing each batch.
5. Verify stored-format counts and successful receiver deliveries before retiring any AES key ID or Fernet read key. Keep backups and rollback keys until the rollback window closes.

The default remains Fernet. Do not enable AES-GCM production writes or remove Fernet keys just because the new code is deployed. Restrict access to environment settings and database backups.

## SSRF and outbound webhooks

The API and worker validate webhook destinations. The worker repeats DNS validation immediately before delivery, inspects all IPv4 and IPv6 answers, rejects non-global addresses, and opens the socket to one of the exact validated IPs. HTTPS uses the original hostname for TLS SNI and certificate validation. The sender does not use environment proxies or follow redirects. Production registrations require HTTPS.

Residual risks:
- DNS answers can change after registration. The worker intentionally resolves again for each attempt, then pins that attempt's connection.
- A publicly routable destination can itself proxy traffic internally. Application-level validation cannot replace outbound network egress policy.
- HTTP receivers are permitted only outside production. Local/dev use should still target controlled test endpoints.

## Worker lease fencing

- Every new processing claim receives a random per-claim UUID token and bounded expiry.
- Result persistence requires the exact current token. A worker that has lost ownership cannot overwrite the replacement worker's result.
- Failed-attempt state and the next retry intent are committed in one transaction, and retry creation is conditional on the current token check.
- The database transaction is committed before external HTTP is attempted.
- Lease fencing reduces duplicate concurrent execution but does not provide exactly-once delivery. Receivers must still deduplicate by stable event ID.

See Delivery lease contract (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/delivery-leases.md) for the detailed state transitions, legacy-row compatibility and future Java worker requirements.

## Delivery guarantees

Delivery is at least once. A receiver may process a request and lose its response; the sender can only infer failure and retry. Receivers should persist and deduplicate `X-IntegrationHub-Event-ID`. `X-IntegrationHub-Delivery-Id` identifies an individual attempt and changes on retry.

An `Idempotency-Key` is required on the event-trigger API. It is scoped to each webhook subscription. Reusing a key with a different payload returns a conflict.

## Rate limiting and metrics

- Redis counters use one Lua script so increment and expiry are atomic.
- Production rate limiting fails closed if Redis is unavailable.
- Metrics are protected by a separate `X-Metrics-Token` header in production. Do not expose the token in dashboards or logs.
- Avoid logging authorization headers, API keys, passwords, refresh tokens, signing secrets, or request bodies. The JSON formatter redacts sensitive fields and known bearer/API-key string forms.

## Production checklist

- Use unique JWT, Fernet and metrics secrets.
- Keep `DEBUG=false` and configure a strict CORS allowlist.
- Require TLS for public ingress and webhook targets.
- Keep Postgres and Redis reachable only from trusted Render services.
- Enable managed database backups appropriate to the data's criticality and test restoration.
- Rotate keys with the documented overlap process.
- Review API logs and queue/delivery status metrics.
- Run dependency scanning and a security review before handling sensitive or regulated data.

This project has not undergone an independent penetration test or formal security certification.
