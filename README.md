# IntegrationHub

**IntegrationHub is a backend integration platform with a canonical catalog
data model and an expanding partner catalog-ingestion workflow.** It is a
portfolio engineering project focused on reliable external integrations,
secure boundaries, data-quality controls, durable persistence, failure
recovery, observability and deployable operations.

The existing platform supports authenticated integrations, scoped API keys,
signed webhook delivery and a PostgreSQL transactional outbox. The catalog
domain, integrity corrections and Alpha/Beta adapter layer are now on main.
Catalog ingestion orchestration and API routes are implemented on the
integrated PR #12 branch and remain under review. Alpha/Beta are deterministic
simulated partners, not live providers. No production merchant/customer data,
live partner traffic or production deployment is claimed.

## Current implementation status

The verified main commit is `c87bac887126ca00306c257a31c06d4565639bf1`
(11 December 2026). Catalog ingestion is not yet merged into main.

| Capability | Status on main |
|---|---|
| FastAPI integration platform, auth, API keys and webhooks | Implemented |
| PostgreSQL, SQLAlchemy and Alembic | Implemented |
| Redis/RQ outbound webhook worker and transactional outbox | Implemented |
| Health checks, structured logs, request IDs and HTTP/webhook Prometheus metrics | Implemented |
| Catalog domain and migration 0006 | Implemented |
| Catalog ownership constraints, migration 0007 and nullable child availability | Implemented |
| Alpha/Beta adapters, canonical mapping, one-shot HTTP client and deterministic simulators | Implemented |
| Catalog sync/replay API and ingestion service | Draft PR #12, based on PR #13; included in integrated PR #9 CI (299 Python passed, 86% coverage, 0 skipped, 20 Java passed); not merged |
| Catalog acceptance and metrics/database reconciliation | Draft PR #9; integrated CI run 48802872716 passed 299 Python tests, 86% coverage, 0 skips, and 20 Java tests |

### Verified branch and main CI evidence

Main CI for commit `c87bac887126ca00306c257a31c06d4565639bf1`:
[run 48794032806](https://github.com/sharanyasharma8/integration-hub/actions/runs/48794032806)
passed 171 Python tests, 79% repository coverage and 20 Java tests.

| PR | Scope | Current evidence | Status |
|---|---|---|---|
| [#11](https://github.com/sharanyasharma8/integration-hub/pull/11) | Domain integrity and migration 0007 | Merged into main; validated by CI 48782206991 | Merged |
| [#10](https://github.com/sharanyasharma8/integration-hub/pull/10) | Alpha/Beta adapters, HTTP client, simulators | Merged into main; CI 48793630888 passed 171 Python tests, 79% coverage and 20 Java tests | Merged |
| [#13](https://github.com/sharanyasharma8/integration-hub/pull/13) | Partner HTTP client best-effort total request budget | [CI 48802582146](https://github.com/sharanyasharma8/integration-hub/actions/runs/48802582146) passed 178 Python tests, 79% coverage, 20 Java tests; both jobs passed | Open, not merged |
| [#12](https://github.com/sharanyasharma8/integration-hub/pull/12) | Catalog ingestion service, APIs, retry/replay, outbox and metrics | Head `e540f5e`, based on PR #13; covered by integrated PR #9 [CI 48802872716](https://github.com/sharanyasharma8/integration-hub/actions/runs/48802872716) | Draft, not merged |
| [#9](https://github.com/sharanyasharma8/integration-hub/pull/9) | Catalog E2E acceptance, metrics reconciliation, demo setup and docs | Head `66d9880`; [CI 48802872716](https://github.com/sharanyasharma8/integration-hub/actions/runs/48802872716) passed 299 Python tests, 86% coverage, 0 skips and 20 Java tests | Draft, not merged |

The dependency chain is now PR #13 → PR #12 → PR #9; PRs #10 and #11 are
already merged into main. PR #9's exact integrated head has a green CI run:
299 Python tests passed with 86% repository coverage and no skipped tests;
the Java worker job passed all 20 tests. This run includes the real partner
adapters, PostgreSQL ingestion service, Alpha/Beta HTTP simulator acceptance,
transaction/outbox failure handling and Prometheus parser/database reconciliation.
The feature PRs remain unmerged, so these capabilities are not yet on main.

Main's own CI result and the feature-branch result are separate evidence.
Do not combine their test counts into a single main result.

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
in draft PR #12. Do not describe those endpoints as deployed or merged until
PR #12 is merged and the application is deployed with the required migrations.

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

The integrated PR #12 branch implements the synchronous ingestion service/API,
savepoint record processing, retry/replay, outbox notification intents and
catalog metrics. Its current head is the base of PR #9 and is covered by the
green integrated CI run 48802872716: 299 Python tests passed, repository
coverage was 86%, no tests were skipped, and the Java worker passed 20 tests.
PR #12 remains unmerged. No live partner traffic or production deployment is
claimed.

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
`/docs`. The catalog routes below are implemented on draft PR #12 and are
not yet on main.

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

### Catalog routes in PR #12 (not on main yet)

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

### Retry, failure and transaction contract in PR #12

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
aggregate counts/IDs, not raw catalog data. A transaction-level failure is
intended to roll those writes back and persist a failed run separately, but
The integrated PR #9 CI run 48802872716 passed the transaction-failure
audit/counter regression together with the actual Alpha/Beta adapter tests.
The CI suite also executes the no-run health and Prometheus parser/database
reconciliation regressions.

Replay creates a new run with `replay_of_run_id` and a stable key
`replay-{original_run_id}`. When the original run has a stored raw snapshot,
the adapter re-normalizes and processes that envelope; a transport-failed run
without a snapshot performs a new bounded partner fetch. Replaying the same
original again returns the existing replay run.

### Catalog Prometheus names in PR #12 (not on main)

- `integrationhub_catalog_ingestion_duration_seconds{partner_type,status}` (histogram)
- `integrationhub_catalog_partner_request_duration_seconds{partner_type,outcome}` (histogram)
- `integrationhub_catalog_partner_retries_total{partner_type,classification}` (counter)
- `integrationhub_catalog_ingestion_runs_total{partner_type,status}` (DB-derived gauge)
- `integrationhub_catalog_ingestion_records_total{partner_type,outcome}` (DB-derived gauge)
- `integrationhub_catalog_sync_retries_total{partner_type}` (DB-derived gauge)
- `integrationhub_catalog_rejected_records_total{partner_type}` (DB-derived gauge)
- `integrationhub_catalog_unmapped_categories_total{partner_type}` (DB-derived gauge)

Database-derived metric labels are bounded partner/status/outcome values; they
must not include product, merchant, store, integration or run IDs. PR #12
corrects the metrics route's newline formatting. The Prometheus parser and PostgreSQL reconciliation test is present in the
integrated PR #9 branch and passed in CI run 48802872716.

## Observability

Main currently exposes HTTP and webhook metrics only. PR #12 adds
the catalog series listed above and fixes the custom metric newline formatter.
PR #9 contains a Prometheus parser/database reconciliation test on top of the
integrated PR #12 code. The exact combined PR #9 CI run 48802872716 passed
with no skipped tests.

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
