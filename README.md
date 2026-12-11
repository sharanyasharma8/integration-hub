# IntegrationHub

**IntegrationHub is a backend integration platform with a canonical catalog
data model and an expanding partner catalog-ingestion workflow.** It is a
portfolio engineering project focused on reliable external integrations,
secure boundaries, data-quality controls, durable persistence, failure
recovery, observability and deployable operations.

The existing platform supports authenticated integrations, scoped API keys,
signed webhook delivery and a PostgreSQL transactional outbox. The catalog
domain and canonical DTO contract are now implemented. Partner Alpha/Beta
adapters and the actual ingestion workflow are still being integrated; this
repository does not claim a live Uber integration, production merchant
customers or production partner traffic.

## Current implementation status

The current `main` commit is
`5809138b84a2ae964751f12486328513cbecf6ae` (11 December 2026).

| Capability | Status on main |
|---|---|
| FastAPI integration platform, auth, API keys and webhooks | Implemented |
| PostgreSQL, SQLAlchemy and Alembic | Implemented |
| Redis/RQ outbound webhook worker and transactional outbox | Implemented |
| Health checks, structured JSON logs, request IDs and HTTP/webhook Prometheus metrics | Implemented |
| Catalog merchant/store/connection domain | Implemented |
| Canonical category/product/variant/modifier and ingestion run/record schema | Implemented |
| Partner-neutral catalog DTO and field-presence semantics | Implemented |
| Partner Alpha/Beta adapters and local deterministic simulators | Open draft [PR #10](https://github.com/sharanyasharma8/integration-hub/pull/10), not yet on main |
| Account 1 integrity follow-up (migration 0007, partner identity and ownership FKs) | Open PR #11; CI run 48782206991 passed 93 Python tests / 76% coverage / 20 Java tests; not merged |
| Updated Alpha/Beta adapters with identity, patch and duplicate semantics | Draft PR #10; CI run 48782496379 passed 153 Python tests / 79% coverage / 20 Java tests; not merged |
| Catalog ingestion API/service, retry/replay orchestration | Pending integration |
| Catalog-specific Prometheus metrics and metric/database reconciliation tests | Pending integration |

### Current main CI evidence

[GitHub Actions run 48777963070](https://github.com/sharanyasharma8/integration-hub/actions/runs/48777963070)
passed for the exact main commit above:

- **89 Python tests passed**
- **76% Python line coverage**
- **20 Java worker tests passed**
- Ruff, PostgreSQL migration/integration checks, Docker build and Java worker
  verification passed.

These are results for current `main`, not a claim that the unfinished
partner-to-database ingestion workflow has passed end-to-end acceptance.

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

**Scope note:** these tables and DTOs do not themselves run ingestion. The
service that fetches partner data, upserts catalog rows, records partial
success, rejects stale updates, retries failures and replays runs is still
pending. Do not treat a schema constraint or allowed status value as proof of
workflow behaviour.

## Simulated partner systems

Partner Alpha and Partner Beta are simulated partner systems, not live
providers. Their adapter code, fixture payloads and opt-in local simulator
routes are in [PR #10](https://github.com/sharanyasharma8/integration-hub/pull/10)
and are not yet in the current main branch.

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

The catalog flow expresses the integration target. Partner adapter code is in
draft PR #10; the ingestion workflow and catalog metrics are not on main yet.
No atomic catalog-plus-webhook-outbox transaction is claimed.

### Code organization

```text
app/
  core/          settings, database, Redis, auth dependencies, rate limits, metrics
  exceptions/    typed domain exceptions
  middleware/    request correlation, structured logs, safe error responses
  models/        SQLAlchemy entities, including canonical catalog domain
  partners/      pending Alpha/Beta adapters in PR #10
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

The current OpenAPI schema is served at `/openapi.json`; Swagger UI is at
`/docs`. Catalog schema tables are implemented, but catalog management and
ingestion HTTP routes are not yet present on main.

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

## Observability

Current metrics cover HTTP request count/duration, webhook queue depth,
delivery counts by status, retry attempts and average delivery duration.
They do not yet include catalog partner requests, catalog run outcomes,
product outcomes, quarantined records, partner retries, ingestion duration or
unmapped categories.


**Known formatting issue:** the database-derived webhook metric lines in
`app/routes/v1/metrics.py` currently use a double-escaped newline delimiter
(two literal backslashes followed by `n`) rather than an actual line break.
This may make the custom webhook series invalid Prometheus exposition. The
issue is recorded for Account 3, owner of the shared metrics integration; it
is not modified in Account 4's branch.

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
