# IntegrationHub

**IntegrationHub is a backend integration platform for managing third-party integrations, scoped API keys, and signed webhook delivery.** It is a portfolio project focused on backend reliability, security boundaries, persistence, observability, and deployable operations.

A user creates an integration, issues an API key scoped to it, and registers webhook subscriptions. A machine client triggers an event with an idempotency key. IntegrationHub records each delivery intent in PostgreSQL, dispatches work asynchronously through Redis/RQ, signs the canonical payload with HMAC-SHA256, and preserves an audit trail for every attempt.

## Current status

- FastAPI application and RQ worker are containerized.
- PostgreSQL migrations are managed by Alembic.
- GitHub Actions runs unit and live PostgreSQL/Redis integration tests.
- \`render.yaml\` defines a Render web service, background worker, Key Value instance, and Postgres database.
- Render deployment has **not** been run from this repository change. The Blueprint must be reviewed and applied in the Render dashboard, with the required secrets supplied.

**Cost warning:** the checked-in Render Blueprint uses paid compute plans for the web service, worker, Redis Key Value, and Postgres. This is deliberate: the full durable webhook pipeline needs a continuously available worker and persistent services. Render Free has no free background-worker plan; Free Key Value is in-memory and loses state on restart, while Free Postgres expires after 30 days. Do not apply this Blueprint without reviewing the current [Render compute plans](https://render.com/docs/compute-plans) and [Free service limits](https://render.com/docs/free).

## Capabilities

### Identity and access
- Email/password registration and login with bcrypt password hashing.
- Short-lived JWT access tokens and revocable, rotating refresh tokens stored as SHA-256 hashes.
- API keys scoped to an Integration, stored as SHA-256 hashes, displayed only once, and individually revocable/rotatable.
- Ownership-scoped queries prevent one user from reading or mutating another user's integrations, keys, or webhooks.

### Integrations and webhooks
- Create, list, read, update, enable, disable, and delete integrations.
- Register, list, and deactivate webhook subscriptions.
- HMAC-SHA256 signature over canonical JSON bytes, sent in \`X-IntegrationHub-Signature\`.
- Stable \`X-IntegrationHub-Event-ID\` across subscribers and retries; unique \`X-IntegrationHub-Delivery-Id\` for each attempt.
- Required \`Idempotency-Key\` on event triggers; reuse with a different payload returns a conflict.
- Attempt-level audit history with status, response code, bounded response snippet, latency, retry scheduling, and manual retry.

### Operations
- Redis-backed atomic fixed-window rate limits; production fails closed if Redis is unavailable.
- PostgreSQL transactional outbox so an event intent is durable before it is published to RQ.
- Recovery leases let the dispatcher re-enqueue pending work after a worker or Redis interruption.
- DNS A/AAAA validation plus connection-level IP pinning prevents a second DNS lookup between validation and the outbound socket connection.
- Redirects and ambient proxy settings are not followed for webhook deliveries.
- HTTPS is required for webhook destinations in production.
- Versioned Fernet/AES-256-GCM encryption for webhook signing secrets; Fernet remains the default writer, while Python/Java support dual reads and verified key rotation.
- Request IDs, JSON logs with credential redaction, health/readiness routes, and token-protected Prometheus metrics.

## Architecture

### Event and delivery flow

\`\`\`mermaid
flowchart LR
    Client[Integration client] -->|API key + Idempotency-Key| API[FastAPI]
    API -->|insert delivery intent| DB[(PostgreSQL)]
    DB -->|pending outbox rows| Dispatcher[Outbox dispatcher]
    Dispatcher -->|enqueue job| Redis[(Redis / RQ)]
    Redis --> Worker[RQ worker]
    Worker -->|claim + persist attempt| DB
    Worker -->|resolve, validate, pin IP, sign| Receiver[Webhook receiver]
    Worker -->|record result / next attempt| DB
    DB -->|delivery history| API
\`\`\`

### Code organization

\`\`\`
app/
  core/          settings, database, Redis, auth dependencies, rate limits, metrics
  exceptions/    typed domain exceptions
  middleware/    request correlation, structured logs, safe error responses
  models/        SQLAlchemy entities
  repositories/  persistence queries and transactional operations
  routes/v1/     HTTP endpoints
  schemas/       Pydantic API contracts
  services/      auth, integration, API-key and webhook business logic
  utils/         HMAC, SSRF validation/pinned HTTP, secret encryption
  workers/       RQ worker, outbox dispatcher, webhook delivery job
alembic/         versioned database migrations
tests/           unit and PostgreSQL/Redis integration tests
render.yaml      Render deployment Blueprint
\`\`\`

## Delivery semantics: at-least-once, not exactly-once

A network timeout does not prove that a receiver failed to process a request. The receiver might have committed its work and lost the response. Retrying can therefore produce a duplicate. IntegrationHub does not claim exactly-once HTTP delivery.

Instead:
1. A caller sends an \`Idempotency-Key\`. The key is unique per webhook subscription and prevents duplicate event creation on repeated trigger requests.
2. All subscribers in one accepted event fan-out share one \`event_id\`.
3. Each delivery attempt has its own row and \`delivery_id\`, while retries retain the original \`event_id\`.
4. The receiver should persist processed \`X-IntegrationHub-Event-ID\` values and treat repeats as already handled.

Automatic retry policy:
- Network/connect/read errors: retry.
- HTTP 408, 425, 429 and 5xx: retry with exponential delay and bounded jitter.
- Other 4xx and redirects: do not retry automatically.
- Retry count, base delay, maximum delay, request timeout and response-body cap are configurable.

The database is the source of truth for pending delivery work. Redis/RQ is the execution transport; a Redis outage does not undo a committed delivery intent.

## Security model

| Surface | Control |
|---|---|
| Passwords | bcrypt; request schemas reject unsupported over-72-byte passwords |
| JWTs | HMAC algorithms only; type, subject, expiry and refresh JTI validation |
| Refresh sessions | SHA-256 token hashes, row-locked rotation, revocation |
| API keys | High-entropy values, SHA-256 lookup hash, prefix-only listing |
| Webhook signing secrets | Versioned Fernet/AES-GCM envelopes; authenticated dual reads and active/previous key rings |
| Webhook SSRF | HTTP(S) only, reject credentials/local/reserved IPs, inspect all DNS answers, pin connect IP, disable redirects and proxies |
| Production webhook transport | HTTPS-only |
| Request abuse | Redis Lua fixed-window rate limiting; fail closed in production |
| Observability | Request IDs and redacted logs; metrics endpoint requires a separate token |
| Browser origin policy | Explicit non-local CORS allowlist in production |

See [Security and threat model](docs/SECURITY.md) for threat boundaries and remaining risks.


## Cross-language delivery contract

Each delivery stores its queryable JSONB payload alongside immutable `payload_body` bytes and a `payload_format_version`. New FastAPI writes use format version 1; a database compatibility trigger assigns version 2 to legacy application inserts during a rolling deployment. Both versions are treated as opaque bytes by the worker. Retries and fan-out subscribers reuse the same bytes, and HMAC-SHA256 signs the exact bytes sent by HTTP. Deploy migrations sequentially: commit `0004_payload_body_v1` first, then run `alembic upgrade head` for the historical backfill. Old and new delivery workers must not run concurrently; drain the old RQ workers before enabling the byte-aware worker.

The shared HMAC and AES-256-GCM golden vectors live in `contracts/fixtures/`. Python and Java now share Fernet/AES-GCM dual-read support. Python continues to write Fernet by default; AES-GCM writes are opt-in through WEBHOOK_SECRET_ENCRYPTION_FORMAT=aes256gcm and require a configured active key ID/keyring. Existing rows are converted only with the verified rotation utility after staging checks.

See [Webhook cross-language contracts](docs/WEBHOOK_CROSS_LANGUAGE_CONTRACTS.md) for the byte-level formats, key/AAD rules and Java acceptance gates.


## Optional Java delivery worker

A standalone Spring Boot worker is available as an opt-in alternative to the existing Python/RQ delivery engine. It remains disabled by default and is not selected by the current Render Blueprint. The Java process uses the same PostgreSQL claim tokens, payload-byte and cryptographic contracts. It has passed the shared crypto and PostgreSQL integration tests in CI; it has not been staged or deployed. See [Java worker operations](docs/JAVA_WORKER.md) before attempting a staging cutover.

## Technology stack

| Area | Technology |
|---|---|
| API | Python 3.12, FastAPI, Pydantic v2 |
| Persistence | PostgreSQL 16, SQLAlchemy 2.0, Alembic |
| Queue / rate limiting | Redis 7, RQ, Redis Lua |
| Authentication | PyJWT, bcrypt, Passlib |
| Secret encryption | Cryptography Fernet and AES-256-GCM |
| Outbound delivery | Pinned stdlib HTTP/TLS socket, canonical HMAC-SHA256 |
| Observability | Prometheus client, structured JSON logs |
| Runtime | Docker multi-stage image, Docker Compose |
| Tests | pytest, pytest-cov, Ruff, PostgreSQL and Redis service containers |
| Deployment | Render Blueprint |

## Run locally

### Requirements
- Python 3.12
- Docker Engine and Docker Compose plugin (recommended)
- Or local PostgreSQL 16 and Redis 7 if running without Docker

### Docker Compose

\`\`\`bash
cp .env.example .env
\`\`\`

Generate a JWT secret and Fernet key:

\`\`\`bash
python -c "import secrets; print(secrets.token_urlsafe(64))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
\`\`\`

Paste the outputs into \`.env\` as \`JWT_SECRET_KEY\` and \`WEBHOOK_ENCRYPTION_KEY\`. The example file deliberately leaves the encryption key blank. Then start the stack:

\`\`\`bash
docker compose up --build
\`\`\`

The API container runs \`alembic upgrade head\` before starting Uvicorn. The worker starts separately.

- API: [http://localhost:8000](http://localhost:8000)
- Swagger UI: [http://localhost:8000/docs](http://localhost:8000/docs)
- ReDoc: [http://localhost:8000/redoc](http://localhost:8000/redoc)
- Liveness: [http://localhost:8000/api/v1/health/live](http://localhost:8000/api/v1/health/live)
- Readiness: [http://localhost:8000/api/v1/health/ready](http://localhost:8000/api/v1/health/ready)

Stop services with \`docker compose down\`. Add \`--volumes\` only when you intentionally want to delete the local Postgres data volume.

### Without Docker

Create and activate a virtual environment, install dependencies, and set the same environment variables in \`.env\`:

\`\`\`bash
python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell:
# .venv\\Scripts\\Activate.ps1

pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --reload
\`\`\`

In a second terminal, start the worker:

\`\`\`bash
python -m app.workers.worker
\`\`\`

## API summary

The complete OpenAPI document is generated at \`/openapi.json\` and the interactive docs are at \`/docs\`.

| Area | Endpoints |
|---|---|
| Auth | \`POST /api/v1/auth/register\`, \`/login\`, \`/refresh\`, \`/logout\`; \`GET /auth/me\` |
| Integrations | \`POST/GET /api/v1/integrations\`, \`GET/PATCH/DELETE /integrations/{id}\`, \`POST /integrations/{id}/enable\`, \`/disable\` |
| API keys | \`POST/GET /api/v1/integrations/{id}/api-keys\`, \`POST .../{key_id}/rotate\`, \`DELETE .../{key_id}\` |
| Webhooks | \`POST/GET /api/v1/integrations/{id}/webhooks\`, \`DELETE .../{webhook_id}\`, \`GET .../{webhook_id}/deliveries\`, \`POST .../{delivery_id}/retry\` |
| Event trigger | \`POST /api/v1/events/trigger\` (API key + required \`Idempotency-Key\`) |
| Health | \`GET /api/v1/health/live\`, \`GET /api/v1/health/ready\` |
| Metrics | \`GET /api/v1/metrics\` (production requires \`X-Metrics-Token\`) |

### Example: trigger an event

\`\`\`bash
curl -X POST http://localhost:8000/api/v1/events/trigger \\
  -H "Content-Type: application/json" \\
  -H "X-API-Key: ihub_your_raw_key" \\
  -H "Idempotency-Key: order-2026-000123-created" \\
  -d '{"event_type":"order.created","payload":{"order_id":"2026-000123"}}'
\`\`\`

The raw API key is returned only when it is created or rotated. Do not paste real keys into logs, issue descriptions, or source control.

## Tests and CI

Install development dependencies:

\`\`\`bash
pip install -r requirements-dev.txt
\`\`\`

Run the local suite:

\`\`\`bash
PYTHONPATH=. pytest -q
\`\`\`

Run coverage:

\`\`\`bash
PYTHONPATH=. pytest --cov=app --cov-report=term-missing
\`\`\`

The full CI workflow starts disposable PostgreSQL 16 and Redis 7 services, compiles the code, runs Ruff, validates the Render Blueprint and Docker Compose config, builds the production image, applies migrations, and runs unit plus integration tests. The integration suite exercises database idempotency/outbox behavior and Redis-backed atomic rate limits; it does not send real outbound webhooks.

### Latest verified run

[GitHub Actions run #46679018660](https://github.com/sharanyasharma8/integration-hub/actions/runs/46679018660) passed on commit `4d1fa8b9b610de3eb86f0ac26472433b4b6cd0e9` on 1 December 2026:

- Ruff and Python compilation passed.
- Render Blueprint structure and Docker Compose validation passed.
- Production Docker image build passed.
- Alembic migration from the initial schema to the current head passed.
- **45 tests passed** against the CI PostgreSQL 16 and Redis 7 services.
- Reported line coverage: **69%**.

This verifies the automated checks in CI. It is not a penetration test, formal security certification, production load test, or a deployed Render smoke test.

## Deploy on Render

The repository-root [\`render.yaml\`](render.yaml) defines:
- A Docker-based FastAPI web service.
- A separate Docker-based RQ background worker.
- A private Render Key Value instance for Redis.
- A private Render Postgres database.
- Pre-deploy Alembic migrations and a readiness health check.

Before applying the Blueprint:
1. Review the paid plans in \`render.yaml\`; this topology is **not a free-tier deployment**.
2. Set \`WEBHOOK_ENCRYPTION_KEY\` to a valid key from \`Fernet.generate_key()\`.
3. Set \`METRICS_TOKEN\` to a unique random value of at least 32 bytes.
4. Set \`CORS_ALLOWED_ORIGINS\` to a JSON array of exact origins allowed to call the API, e.g. \`["https://your-dashboard.example"]\`. Do not use \`*\`.
5. Confirm that the web and worker services receive the same encryption key and database/Redis URLs.
6. Apply the Blueprint and wait for both services and the managed data services to become healthy.

Detailed steps, secret rotation and rollback notes are in [the Render deployment runbook](docs/RENDER_DEPLOYMENT.md). Do not deploy production secrets through a committed \`.env\` file.

### Free-tier demo deployment

A separate, non-production [free-tier staging Blueprint](render.staging.yaml) is maintained on the `ops/integrationhub-staging` branch. It uses one Render Free web service to supervise both FastAPI and the Python/RQ worker, plus one Render Free Key Value instance. PostgreSQL must be supplied by a separate free provider because this Render workspace already uses its free Postgres allocation. The demo has cold starts, ephemeral Redis, limited monthly quotas and no continuous worker availability; it must not be described as production-grade or as providing durable webhook processing. See [Free-tier staging operations](docs/FREE_TIER_STAGING.md) for exact setup steps and limitations.

## Research and design references

The implementation uses established distributed-systems principles; the papers below are design references, not claims that the project reproduces their results.

1. **J. H. Saltzer, D. P. Reed, D. D. Clark (1984), “End-to-End Arguments in System Design,” ACM Transactions on Computer Systems 2(4), 277–288.** DOI: [10.1145/357401.357402](https://doi.org/10.1145/357401.357402). The paper discusses why duplicate suppression, crash recovery and delivery acknowledgements need end-to-end support. IntegrationHub therefore persists event identity and deduplication state in PostgreSQL rather than relying on the queue alone.
2. **Butler W. Lampson (1993), “Reliable Messages and Connection Establishment,” in *Distributed Systems*, pp. 251–281.** [Chapter PDF](https://6826.csail.mit.edu/2017/papers/reliablemsg.pdf). It explains why true exactly-once processing requires durable receiver state. IntegrationHub documents at-least-once delivery and supplies a stable event ID so receivers can deduplicate.
3. **Jeffrey Dean and Luiz André Barroso (2013), “The Tail at Scale,” Communications of the ACM 56(2), 74–80.** DOI: [10.1145/2408776.2408794](https://doi.org/10.1145/2408776.2408794). The work studies latency variation in large distributed services. IntegrationHub uses explicit outbound timeouts, bounded response reads and asynchronous delivery so a slow receiver does not block the event-triggering request.
4. **Nah-Oak Song, Byung-Jae Kwak and Leonard E. Miller (2003), “On the Stability of Exponential Backoff,” Journal of Research of the National Institute of Standards and Technology 108(4), 289–297.** DOI: [10.6028/jres.108.027](https://doi.org/10.6028/jres.108.027). This analyzes randomized exponential backoff in shared-channel contention. It is relevant background for randomized retry timing, though its model is not HTTP webhook delivery.
5. **Chris Richardson, “Transactional outbox,” Microservices.io pattern catalog.** [Pattern description](https://microservices.io/patterns/data/transactional-outbox.html). This practical pattern motivates writing the delivery intent in the same PostgreSQL transaction before relaying it to Redis/RQ.

## Further documentation

- [Security and threat model](docs/SECURITY.md)
- [Operations and troubleshooting](docs/OPERATIONS.md)
- [Render deployment runbook](docs/RENDER_DEPLOYMENT.md)
- [Migration history](alembic/versions/)
