# Operations

## Process topology

- **API:** FastAPI web process; exposes authentication, integration, API-key, webhook, health and metrics routes.
- **Worker:** RQ process; runs webhook HTTP delivery jobs and a PostgreSQL outbox dispatcher thread.
- **Postgres:** durable source of truth for users, integrations, credentials, webhook registrations and attempt rows.
- **Redis:** RQ transport and fixed-window rate-limit counter store.

The API process does not publish webhook jobs directly to Redis. It commits delivery rows first. The worker dispatcher polls due pending rows, enqueues them, then records a queue lease.

## Health endpoints

- GET /api/v1/health/live: process liveness only. It does not require Postgres or Redis.
- GET /api/v1/health/ready: readiness. Returns 200 only when Postgres and Redis are reachable.
- GET /api/v1/metrics: Prometheus text format; in production, send X-Metrics-Token.

## Useful commands

~~~bash
# Current migration revision
alembic current

# Apply the additive expansion and commit it so the old-writer trigger is visible
alembic upgrade 0004_payload_body_v1

# Backfill historical rows and enforce the immutable body constraint
alembic upgrade head

# Verify all stored webhook secrets without writing
python -m app.utils.rotate_webhook_secrets

# After configuring the AES-GCM keyring and validating staging, explicitly
# enable AES-GCM writes and convert historical rows in verified batches
WEBHOOK_SECRET_ENCRYPTION_FORMAT=aes256gcm python -m app.utils.rotate_webhook_secrets --apply

# Run tests
PYTHONPATH=. pytest -q

# Local services
docker compose up --build
docker compose logs -f api worker
~~~

## Delivery troubleshooting

1. Confirm the API returned 202 and a delivery ID.
2. Check webhook_deliveries for the attempt status, event_id, response code, error category, latency and next retry time.
3. Check worker logs for a delivery ID and outbox-dispatch log entries.
4. Check Redis availability and queue depth.
5. For destination rejections, verify the target uses HTTPS in production and resolves only to globally routable A/AAAA addresses.
6. If a receiver may have processed an event despite a timeout, search its records using X-IntegrationHub-Event-ID before manually replaying.

A delivery row that remains pending beyond the processing lease should be redispatched by the outbox polling loop. Explicit worker leases use a fresh lease_token as a fencing value. An expired worker cannot overwrite a later worker's state or create a retry after a takeover. See DELIVERY_LEASES.md for the claim and recovery rules.

## Payload and cross-language contract

The API persists immutable request bytes in payload_body; new writes use format version 1 and legacy application inserts are bridged as format version 2 by a database trigger. Run the additive revision 0004 separately and let it commit before running the backfill revision at head; the Render Blueprint does this in one pre-deploy command containing two sequential Alembic invocations. The Python worker signs and sends the exact stored bytes. The Java worker must do the same and must not independently serialize the JSONB payload field. See WEBHOOK_CROSS_LANGUAGE_CONTRACTS.md.

## Safe release procedure

1. Apply the new image to a staging environment with a copy of representative schema (never production secrets).
2. Run migrations and verify alembic current.
3. Verify readiness, auth, integration ownership, API-key rotation, webhook create/list, event trigger and signature validation.
4. Stop Redis briefly in staging and verify the API still commits pending delivery rows; restore Redis and verify the outbox dispatches them.
5. Force a receiver 500/429/timeout and verify retry rows retain the original event ID and request bytes.
6. Confirm logs do not contain raw credentials or full response bodies.
7. Deploy production using Render's deploy and migration sequence; observe web and worker health before routing normal traffic.

## Known operational boundaries

- A process or host can fail after a receiver accepts a webhook but before success is recorded. This is why delivery is at-least-once and receiver-side deduplication is required.
- Metrics contain process-local HTTP request histograms plus shared database delivery counts and Redis queue depth. Run one scrape per API process if scaling horizontally.
- The sample Render Blueprint uses paid plans. Review current pricing and backup settings in the Render dashboard before applying it.
