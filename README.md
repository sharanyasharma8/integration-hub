# IntegrationHub

**IntegrationHub is a backend integration platform with a canonical catalog
data model and an expanding partner catalog-ingestion workflow.** It is a
portfolio engineering project focused on reliable external integrations,
secure boundaries, data-quality controls, durable persistence, failure
recovery, observability and deployable operations.

The existing platform supports authenticated integrations, scoped API keys,
signed webhook delivery and a PostgreSQL transactional outbox. The catalog
domain, integrity corrections, Alpha/Beta adapters and synchronous catalog
ingestion workflow are merged into main. PR #9 also merged the integrated
acceptance, operations regression and documentation layer. Alpha/Beta are
deterministic simulated partners, not live providers. No production
merchant/customer data, live partner traffic or production deployment is claimed.

## Current implementation status

The latest code-bearing commit with full CI validation is
`c8cfc86ea3f2aa0c7c334a917b7bcfbb0a4dc205` (12 December 2026). The current main HEAD is the
 documentation-only follow-up `b958c73809f13aafd624b794d88f7c85a5e71156`. It contains
the catalog domain, Alpha/Beta partner adapters, the partner timeout follow-up,
synchronous catalog ingestion API/service, PostgreSQL audit, retry/replay,
transactional outbox integration, metrics, Account 4 acceptance and
lease-backed abandoned-run recovery.

| Capability | Status |
|---|---|
| FastAPI integration platform, auth, API keys and webhooks | Merged |
| PostgreSQL, SQLAlchemy and Alembic | Merged |
| Redis/RQ outbound webhook worker and transactional outbox | Merged |
| Health checks, structured logs, request IDs and Prometheus metrics | Merged |
| Catalog domain, ownership constraints and migrations 0006/0007/0008 | Merged |
| Alpha/Beta adapters, canonical mapping and safe one-shot HTTP client | Merged |
| Catalog ingestion API/service, PostgreSQL audit, retry/replay and metrics | Merged |
| Integrated Alpha/Beta acceptance, operational regressions and documentation | Merged |
| Abandoned catalog-run lease recovery and worker scheduler | Merged in PR #15 |
| Production migration rollout and controlled recovery drill | Not deployed/performed |

### Verified release evidence

- PR #13 merged as `3d474eae4ae0a6de8b53382e7cf3739584ceeaa7`. Exact-head CI
  [#48825207876](https://github.com/sharanyasharma8/integration-hub/actions/runs/48825207876)
  passed both Python/PostgreSQL/Ruff/Docker and Java worker jobs.
- PR #12 merged as `39868350158d1eb650e63e03ac2c0725edf20276`. Exact retargeted
  candidate CI
  [#48825886331](https://github.com/sharanyasharma8/integration-hub/actions/runs/48825886331)
  passed 254 Python tests, 82% repository coverage, Ruff, PostgreSQL and Docker
  checks, plus 20 Java tests and the runtime image build.
- PR #9 merged as `cb5d09305632bacd5e5248deffd1b00a54d7b624`. Exact-head CI
  [#48826983781](https://github.com/sharanyasharma8/integration-hub/actions/runs/48826983781)
  passed 303 Python tests, 86% coverage, zero skips, Ruff, PostgreSQL, Docker,
  and 20 Java tests plus the runtime image build.
- PR #15 merged as `f096bbc98794c52210972af04ffc5bf439e18a2a`. It adds migration
  0008, lease/fencing, an immediate-and-periodic recovery sweep in the existing
  RQ worker, an operator CLI, metrics and PostgreSQL tests. Exact-head CI
  [#48969093285](https://github.com/sharanyasharma8/integration-hub/actions/runs/48969093285)
  passed 314 Python tests, 86% coverage, Ruff, PostgreSQL and Docker checks,
  plus 20 Java tests and the Java runtime image build.

These results establish code and CI validation, not live partner traffic or
production deployment. Recovery still requires a coordinated migration 0008
cutover (pre-0008 API writers must be paused and drained), deployment of the
matching API/RQ worker revision, confirmation of the successful periodic sweep
log, and a controlled PostgreSQL recovery drill. The CLI is for preview and
operator-triggered recovery; automatic sweeps run in the existing RQ worker.

## Why the system exists

Integration systems fail at boundaries: credentials expire, partners rate
limit clients, schemas evolve, records are incomplete, workers restart and
network requests can time out after a receiver has already acted. A credible
integration platform needs durable identity, explicit data validation,
idempotency, bounded retries, observable state and a recovery path that can be
verified from stored data.

IntegrationHub provides the existing authentication and webhook-delivery
foundation and the canonical catalog persistence contract. The remaining
ingestion orchestration is being built against that contract.

## Existing platform capabilities

### Identity and access

- Email/password registration and login with bcrypt password hashing.
- Short-lived JWT access tokens and revocable, rotating refresh tokens stored
  as SHA-256 hashes.
- API keys scoped to an Integration, stored as SHA-256 hashes, displayed only
  once and individually revocable/rotatable.
- Ownership-scoped queries for integrations, credentials and webhooks.

### Integrations and outbound webhooks

- Create, list, read, update, enable, disable and delete integrations.
- Register, list and deactivate webhook subscriptions.
- HMAC-SHA256 signatures over canonical request bytes.
- Stable event IDs across subscribers/retries and unique delivery IDs per
  attempt.
- Required `Idempotency-Key` on event triggers; reuse with a different
  payload returns a conflict.
- Attempt-level history, retry scheduling and manual delivery retry.

### Reliability and operations

- PostgreSQL transactional outbox: delivery intent is committed before RQ
  publication.
- Redis/RQ transports delivery work; pending PostgreSQL rows remain the
  durable source of truth.
- Recovery leases and fencing prevent a stale worker from overwriting a
  replacement worker's result.
- Bounded webhook retries for network/connect/read failures and HTTP 408, 425,
  429 and 5xx, with exponential delay and bounded jitter.
- DNS A/AAAA validation, connection-level IP pinning, no redirects/proxies for
  webhook deliveries and HTTPS-only production destinations.
- Encrypted webhook signing secrets with versioned Fernet/AES-256-GCM support.
- JSON logs, request IDs, liveness/readiness routes and token-protected
  Prometheus metrics.

Webhook delivery is **at least once**, not exactly once. A receiver may have
processed a request before the sender lost the response. Receivers should
deduplicate by `X-IntegrationHub-Event-ID`.

## Catalog domain and canonical data contract

The canonical catalog domain was merged in migration
`0006_catalog_domain`:

| Entity | Purpose |
|---|---|
| `Merchant` | User-owned merchant identity, unique by owner and external merchant ID |
| `Store` | Merchant store, unique by merchant and external store ID |
| `CatalogConnection` | One partner/store/merchant binding per Integration, with partner schema version and sync timestamp fields |
| `CatalogCategory` | Partner category identity plus optional canonical mapping |
| `CatalogProduct` | Integration-scoped product identity, price, currency, availability, category and source timestamp |
| `ProductVariant` | Product variants with SKU and optional price override |
| `ModifierGroup` / `ModifierOption` | Product customisation groups and selectable options |
| `CatalogIngestionRun` | Run idempotency key, schema version, payload hash, state, counts and replay lineage |
| `CatalogIngestionRecord` | Per-record outcome, raw record and structured validation errors |

Database unique constraints scope external IDs to their owning integration,
merchant, product or modifier group. Money uses fixed-precision Numeric/
Decimal fields, and the migration adds checks for currency length,
non-negative product prices, availability values and consistent modifier
selection bounds.

The shared `app.schemas.catalog` DTO contract uses
`CanonicalProduct.present_fields` to distinguish:
- An omitted field (leave existing data unchanged).
- An explicitly supplied null (clear a nullable field).
- An explicitly supplied empty collection (clear that collection).

Invalid individual source records can be represented with structured adapter
errors and a missing canonical product; a malformed whole snapshot fails DTO
validation. See [Catalog ingestion design](docs/CATALOG_INGESTION_DESIGN.md).

**Scope note:** main now contains the catalog domain, migration 0007 and the
Alpha/Beta adapter layer. The ingestion orchestration and catalog APIs remain
The catalog routes are merged into main through PR #12. Do not treat them
as deployed until the application and required Alembic migrations are applied.

## Simulated partner systems

Partner Alpha and Partner Beta are simulated partner systems, not live
providers. Their adapter code, fixture payloads and opt-in local simulator
routes are merged into main through PR #10. Both adapters emit the required
external merchant/store snapshot identity and preserve the difference between
omitted and explicitly empty nested modifier options.

The proposed contracts are intentionally different:
- **Alpha:** flat `alpha-v1` catalog payload.
- **Beta:** nested `beta-v2` catalog payload.


**Alpha fixture excerpt (flat `alpha-v1` shape):**

```json
{
  "merchant_id": "merchant-alpha-01",
  "store_id": "store-alpha-01",
  "schema_version": "alpha-v1",
  "catalog_updated_at": "2026-12-11T10:00:00Z",
  "items": [{
    "product_id": "alpha-100",
    "product_name": "Classic Burger",
    "product_price": "249.00",
    "currency": "INR",
    "stock_status": "in_stock",
    "category_code": "burgers",
    "variants": [{"variant_id": "alpha-100-single", "variant_name": "Single patty"}],
    "modifier_groups": [{"group_id": "alpha-100-addons", "group_name": "Add-ons"}]
  }]
}
```

**Beta fixture excerpt (nested `beta-v2` shape):**

```json
{
  "merchant": {"id": "merchant-beta-01"},
  "location": {"id": "store-beta-01", "currency": "INR"},
  "catalog": {
    "version": "beta-v2",
    "updated_at": "2026-12-11T10:00:00Z",
    "products": [{
      "item": {"sku": "BETA-200", "label": "Paneer Wrap"},
      "amount": {"value": "199.00", "currency": "INR"},
      "availability": {"state": "available"},
      "taxonomy": {"code": "wraps", "label": "Wraps"},
      "variants": [{"variant": {"sku": "BETA-200-REG", "label": "Regular"}}],
      "modifier_sets": [{"selection": {"code": "BETA-200-EXTRAS", "label": "Extras"}}]
    }]
  }
}
```

These abbreviated payloads are copied from deterministic fixture examples in
draft [PR #10](https://github.com/sharanyasharma8/integration-hub/pull/10);
their identifiers and prices are simulated. The complete mapping and failure
scenarios are documented in the pending
[partner adapter contract](https://github.com/sharanyasharma8/integration-hub/blob/feature/partner-adapters/docs/partner-adapters.md).
The adapters normalize both into the shared canonical DTO while preserving
field-presence information, source IDs, decimal prices, product variants,
modifier groups, availability and timestamps. Do not configure them as real
external partner endpoints.

## Architecture

### Existing webhook delivery flow

```mermaid
flowchart LR
    Client[Integration client] -->|API key + Idempotency-Key| API[FastAPI]
    API -->|commit delivery intent| DB[(PostgreSQL)]
    DB -->|pending outbox rows| Dispatcher[Outbox dispatcher]
    Dispatcher -->|enqueue job| Redis[(Redis / RQ)]
    Redis --> Worker[Python or Java worker]
    Worker -->|claim lease + persist attempt| DB
    Worker -->|validate, pin IP, sign| Receiver[Webhook receiver]
```

### Intended catalog flow

```mermaid
flowchart TD
    Alpha[Simulated Partner Alpha] --> Adapter[Partner adapter boundary]
    Beta[Simulated Partner Beta] --> Adapter
    Adapter --> DTO[Canonical catalog DTO]
    DTO --> Validation[Whole-snapshot and record validation]
    Validation -->|accepted records| CatalogDB[(Canonical catalog tables)]
    Validation -->|invalid records| Rejected[(Ingestion record errors)]
    CatalogDB --> Runs[Run history and outcome counts]
    Rejected --> Runs
    Runs --> Metrics[Catalog operational metrics]
```

The synchronous ingestion service/API, savepoint record processing,
retry/replay, outbox notification intents and catalog metrics are merged into
main through PR #12. PR #9's acceptance layer is also merged; exact-head CI
run 48826983781 passed 303 Python tests, zero skips and 86% coverage, plus
20 Java tests, Ruff, PostgreSQL and Docker checks. PR #15 then merged the
abandoned-run recovery feature into main as `f096bbc98794c52210972af04ffc5bf439e18a2a`;
its exact-head CI run 48969093285 passed 314 Python tests, 86% coverage, Ruff,
PostgreSQL, Docker and 20 Java tests. A post-merge audit corrected escaped
newlines and duplicate emission in the new Prometheus gauge. The parser-level
regression and full mainline suite passed in run 48972781170. The follow-up
embedded-migration logging fix and structured scheduler-log assertions passed
current-main CI [#48977052423](https://github.com/sharanyasharma8/integration-hub/actions/runs/48977052423):
315 Python tests, 86% coverage, Ruff, PostgreSQL migration/backfill checks,
Docker, and 20 Java worker tests plus the runtime image build. No live partner
traffic or production deployment is claimed.

### Code organization

```text
app/
  core/          settings, database, Redis, auth dependencies, rate limits, metrics
  exceptions/    typed domain exceptions
  middleware/    request correlation, structured logs, safe error responses
  models/        SQLAlchemy entities, including canonical catalog domain
  partners/      Alpha/Beta adapters and bounded HTTP client
  repositories/  persistence operations
  routes/v1/     auth, integrations, API keys, webhooks, health and metrics
  schemas/       API and canonical catalog DTO contracts
  services/      auth and integration business rules
  utils/         HMAC, URL safety/pinned HTTP and secret encryption
  workers/       RQ worker, outbox dispatcher and webhook delivery
alembic/         versioned PostgreSQL migrations
java-worker/     optional Java webhook-delivery worker
tests/           unit and PostgreSQL/Redis integration tests
docs/            design, operations, security and test traceability
```

## API endpoints

The current main OpenAPI schema is served at `/openapi.json`; Swagger UI is at
`/docs`. The catalog routes below are merged into main through PR #12.

| Area | Existing route examples |
|---|---|
| Auth | `POST /api/v1/auth/register`, `/login`, `/refresh`, `/logout`; `GET /api/v1/auth/me` |
| Integrations | `POST/GET /api/v1/integrations`; `GET/PATCH/DELETE /api/v1/integrations/{id}`; enable/disable actions |
| API keys | `POST/GET /api/v1/integrations/{id}/api-keys`; rotate and revoke actions |
| Webhooks | `POST/GET /api/v1/integrations/{id}/webhooks`; deactivate; delivery history and manual retry |
| Event trigger | `POST /api/v1/events/trigger` |
| Health | `GET /api/v1/health/live`, `GET /api/v1/health/ready` |
| Metrics | `GET /api/v1/metrics` (production requires `X-Metrics-Token`) |

Use `/docs` or `/openapi.json` for the exact request and response schemas
for the deployed revision. No catalog endpoint is listed until it exists in
the current OpenAPI contract.

### Catalog routes

All catalog routes require an authenticated user and enforce Integration
ownership. Partner endpoint URLs and credentials are server configuration,
not caller-provided request fields.

| Method | Route | Purpose |
|---|---|---|
| PUT | `/api/v1/integrations/{integration_id}/catalog-connection` | Configure merchant/store and Alpha/Beta adapter |
| POST | `/api/v1/integrations/{integration_id}/catalog/sync` | Bounded synchronous sync; requires `Idempotency-Key` |
| POST | `/api/v1/integrations/{integration_id}/catalog/ingestions/{run_id}/replay` | Replay stored snapshot or fresh-fetch a transport-failed run |
| GET | `/api/v1/integrations/{integration_id}/catalog/products` | Paginated product/variant/modifier view |
| GET | `/api/v1/integrations/{integration_id}/catalog/ingestions` | Paginated run history |
| GET | `/api/v1/integrations/{integration_id}/catalog/ingestions/{run_id}` | Run detail and per-record outcomes |
| GET | `/api/v1/integrations/{integration_id}/catalog/quarantine` | Rejected/failed record metadata and error codes |
| GET | `/api/v1/integrations/{integration_id}/catalog/health` | Connection state and aggregate counts |

Connection request example:

```json
{
  "merchant_id": "00000000-0000-0000-0000-000000000001",
  "store_id": "00000000-0000-0000-0000-000000000002",
  "partner_type": "alpha",
  "is_enabled": true
}
```

Sync requests have no JSON body. They must send
`Idempotency-Key: <1-to-255-character-key>`. A response contains the run ID,
integration ID, partner schema version, status, payload hash, start/completion
timestamps, received/successful/rejected/skipped/failed counts, optional
`replay_of_run_id`, `error_info` and `reused`. Repeating a key with the same
connection fingerprint returns the same run with `reused=true`; reusing it
with another partner/schema/merchant/store fingerprint conflicts.

### Catalog retry, failure and transaction contract

Default settings:
- `CATALOG_SYNC_OVERALL_TIMEOUT_SECONDS=30`
- `CATALOG_SYNC_MAX_ATTEMPTS=3` (initial attempt plus at most two retries)
- `CATALOG_SYNC_RETRY_BASE_DELAY_SECONDS=0.25`
- `CATALOG_SYNC_RETRY_MAX_DELAY_SECONDS=3.0`
- Partner HTTP defaults: connect 3 s, read 10 s, write 5 s, pool 3 s,
  response cap 1,048,576 bytes.

Timeouts, connection errors, HTTP 408/425/5xx are transient; HTTP 429 is
rate-limited and treats a valid `Retry-After` as a partner-specified minimum;
it is not clipped to the exponential-backoff maximum. If that minimum cannot
fit in the remaining synchronous fetch budget, the run records
`partner_retry_deferred` and `retry_not_before`. Manual replay is blocked
until that time. HTTP 401/403 are authentication/authorization failures and
are not retried.
Other non-success 4xx, malformed JSON/content type/oversize responses and
unsupported schema versions are terminal.

Stable run error codes include `partner_transient_failure`,
`partner_rate_limited`, `partner_authentication_failure`,
`partner_authorization_failure`, `partner_malformed_response`,
`unsupported_partner_schema`, `partner_http_error`,
`catalog_sync_timeout`, `merchant_identity_mismatch`,
`store_identity_mismatch`, `partner_type_mismatch` and
`partner_schema_version_mismatch`. Record-level errors include
`invalid_price`, `database_write_failed` and
`source_version_conflict`.

The run idempotency reservation is committed before partner HTTP. Each source
record is applied in a PostgreSQL savepoint; an invalid record can be
quarantined while independent valid records continue. Final catalog rows,
record audit rows, completed run status and `catalog.sync.completed`
WebhookDelivery outbox rows are committed in one final SQLAlchemy transaction.
The event is created only when at least one record succeeded and contains
aggregate counts/IDs, not raw catalog data. A transaction-level failure rolls
those writes back and persists a failed run and audit record separately. The
PR #9 exact-head CI run 48826983781 passed the transaction-failure audit,
Alpha/Beta acceptance, no-run health and Prometheus/database reconciliation
regressions: 303 Python tests passed with zero skips.

Replay creates a new run with `replay_of_run_id` and a stable key
`replay-{original_run_id}`. When the original run has a stored raw snapshot,
the adapter re-normalizes and processes that envelope; a transport-failed run
without a snapshot performs a new bounded partner fetch. Replaying the same
original again returns the existing replay run.

### Catalog Prometheus names

- `integrationhub_catalog_ingestion_duration_seconds{partner_type,status}` (histogram)
- `integrationhub_catalog_partner_request_duration_seconds{partner_type,outcome}` (histogram)
- `integrationhub_catalog_partner_retries_total{partner_type,classification}` (counter)
- `integrationhub_catalog_ingestion_runs_total{partner_type,status}` (DB-derived gauge)
- `integrationhub_catalog_ingestion_records_total{partner_type,outcome}` (DB-derived gauge)
- `integrationhub_catalog_sync_retries_total{partner_type}` (DB-derived gauge)
- `integrationhub_catalog_rejected_records_total{partner_type}` (DB-derived gauge)
- `integrationhub_catalog_unmapped_categories_total{partner_type}` (DB-derived gauge)
- `integrationhub_catalog_abandoned_runs_recovered_total` (DB-derived gauge; added in PR #15)

Database-derived metric labels are bounded partner/status/outcome values; they
must not include product, merchant, store, integration or run IDs. PR #12
corrects the metrics route's newline formatting. The Prometheus parser and
PostgreSQL reconciliation test passed in exact-head PR #9 CI run 48826983781.
The recovered-run gauge was added in PR #15 and is merged into main. The
post-merge exposition correction and parser regression passed in mainline CI
run 48972781170.

## Observability

Main exposes HTTP, webhook and catalog metrics. The custom database-derived
catalog metric formatter and Prometheus parser/database reconciliation
acceptance are merged. Exact PR #9 CI run 48826983781 passed 303 Python tests
with no skips. PR #15 added the abandoned-run recovery gauge and merged the
feature into main; its post-merge parser-level correction passed in CI
run 48972781170.

For operational investigation, use the
[Catalog ingestion operations runbook](docs/CATALOG_INGESTION_OPERATIONS.md).
It includes read-only queries for catalog connections, run history,
record-level validation outcomes and unmapped categories. These queries
inspect persisted rows; they are not an ingestion or replay interface.

## Run locally

Requirements: Python 3.12 and Docker Engine with the Docker Compose plugin.
For non-Docker execution, use PostgreSQL 16 and Redis 7.

```bash
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(64))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Set the generated values as `JWT_SECRET_KEY` and
`WEBHOOK_ENCRYPTION_KEY` in `.env`, then start the services:

```bash
docker compose up --build
```

The API applies Alembic migrations before Uvicorn starts; the webhook worker
runs as a separate service.

- API: [http://localhost:8000](http://localhost:8000)
- Swagger UI: [http://localhost:8000/docs](http://localhost:8000/docs)
- ReDoc: [http://localhost:8000/redoc](http://localhost:8000/redoc)
- Liveness: [http://localhost:8000/api/v1/health/live](http://localhost:8000/api/v1/health/live)
- Readiness: [http://localhost:8000/api/v1/health/ready](http://localhost:8000/api/v1/health/ready)

Use `docker compose down` to stop services. Add `--volumes` only when
local PostgreSQL data should intentionally be deleted.

For a local non-Docker run:

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --reload
```

In another terminal, run `python -m app.workers.worker`.

## Tests

```bash
pip install -r requirements-dev.txt
PYTHONPATH=. pytest -q
PYTHONPATH=. pytest --cov=app --cov-report=term-missing
ruff check app tests
```

Run the Java worker tests:

```bash
cd java-worker
mvn --batch-mode --no-transfer-progress verify
```

GitHub Actions provisions PostgreSQL 16 and Redis 7, applies Alembic
migrations, runs Python and Java tests, lints, validates Docker/Render
configuration and builds runtime images. See
[Testing and CI evidence](docs/TESTING.md) and the
[Catalog test matrix](docs/CATALOG_INGESTION_TEST_MATRIX.md).

## Further documentation

- [Catalog ingestion design](docs/CATALOG_INGESTION_DESIGN.md)
- [Catalog ingestion operations runbook](docs/CATALOG_INGESTION_OPERATIONS.md)
- [Catalog ingestion test matrix](docs/CATALOG_INGESTION_TEST_MATRIX.md)
- [Platform operations](docs/OPERATIONS.md)
- [Security and threat model](docs/SECURITY.md)
- [Webhook cross-language contracts](docs/WEBHOOK_CROSS_LANGUAGE_CONTRACTS.md)
- [Java worker operations](docs/JAVA_WORKER.md)
- [Render deployment](docs/RENDER_DEPLOYMENT.md)

## Deployment cost note

The checked-in Render Blueprint uses paid compute plans for the web service,
background worker, Redis Key Value and PostgreSQL. Render Free has no free
background-worker plan; Free Key Value is in-memory and loses state on
restart, while Free Postgres has a limited lifetime. Review the current
[Render compute plans](https://render.com/docs/compute-plans) and
[Free service limits](https://render.com/docs/free) before applying the
Blueprint. No Render deployment is claimed by this documentation.
