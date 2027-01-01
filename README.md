# IntegrationHub

A backend platform for secure third-party integrations, webhook delivery, and partner catalog ingestion.

IntegrationHub combines authenticated APIs, durable event delivery, partner adapters, and a canonical catalog model. It is built around explicit ownership, idempotency, bounded retries, persistent audit records, and safe recovery after worker or process failure.

## Features

### Integrations and access
- JWT authentication and integration-scoped API keys.
- Owner-scoped access to integrations, credentials, and webhooks.
- API-key creation, rotation, revocation, and hashed storage.

### Webhook delivery
- HMAC-SHA256 signed requests with stable event IDs.
- PostgreSQL transactional outbox with Redis/RQ dispatch.
- Retry scheduling, delivery history, and manual retry.
- Lease-based worker recovery and stale-worker fencing.
- DNS validation and IP-pinned outbound connections.
- Encrypted webhook secrets with Fernet and AES-256-GCM support.
- Python worker and optional Java delivery worker.

Webhook delivery is at least once, not exactly once. Receivers should deduplicate requests using `X-IntegrationHub-Event-ID`.

### Catalog ingestion
- Alpha and Beta adapters map different partner payloads to one canonical catalog model.
- Field-presence tracking distinguishes omitted fields from explicit nulls and empty collections.
- Per-record validation, quarantine, and PostgreSQL audit history.
- Idempotent sync and replay with bounded partner retries.
- Durable run reservations, database-clock leases, heartbeat renewal, and fencing tokens.
- Automatic recovery of abandoned runs in the existing RQ worker.
- Recovery CLI with dry-run and batch limits.
- Database-derived operational metrics.

Alpha and Beta are deterministic local simulators. No live partner traffic or production deployment is claimed.

## Architecture

```mermaid
flowchart LR
    Client[Integration client] --> API[FastAPI]
    API --> Auth[Authentication and ownership]
    API --> DB[(PostgreSQL)]
    DB --> Outbox[Transactional outbox]
    Outbox --> Dispatcher[Outbox dispatcher]
    Dispatcher --> Queue[Redis / RQ]
    Queue --> Worker[Python or Java worker]
    Worker --> Receiver[Webhook receiver]

    PartnerA[Alpha simulator] --> Adapter[Partner adapters]
    PartnerB[Beta simulator] --> Adapter
    Adapter --> Catalog[Canonical catalog service]
    Catalog --> DB
    Recovery[Lease recovery] --> DB
```

### Main components

| Component | Responsibility |
|---|---|
| FastAPI | Authentication, integration management, webhook and catalog APIs |
| PostgreSQL | Integrations, catalog data, run history, audit records, and outbox |
| Redis/RQ | Queueing outbound webhook deliveries |
| Python worker | Outbox dispatch, webhook delivery, and catalog recovery |
| Java worker | Optional webhook delivery implementation |
| Partner adapters | Validate and normalize Alpha/Beta payloads |
| Prometheus | HTTP, webhook, and catalog operational metrics |

## Catalog data model

The catalog schema includes:

- `Merchant` and `Store`: merchant and store identities.
- `CatalogConnection`: partner, store, merchant, and schema configuration.
- `CatalogCategory` and `CatalogProduct`: canonical categories and products.
- `ProductVariant`, `ModifierGroup`, and `ModifierOption`: product structure.
- `CatalogIngestionRun`: run state, idempotency key, payload hash, counts, and replay lineage.
- `CatalogIngestionRecord`: per-record outcome and validation errors.

Products are unique within an Integration by external product ID. Source timestamps prevent older snapshots from overwriting newer product state.

The canonical DTO records which fields were supplied. An omitted field leaves existing data unchanged; an explicit null clears a nullable field; an empty collection clears that collection.

## API

The API schema is available at `/openapi.json`; Swagger UI is available at `/docs`.

| Area | Routes |
|---|---|
| Authentication | `/api/v1/auth/*` |
| Integrations | `/api/v1/integrations` |
| API keys | `/api/v1/integrations/{id}/api-keys` |
| Webhooks | `/api/v1/integrations/{id}/webhooks` |
| Event intake | `POST /api/v1/events/trigger` |
| Health | `/api/v1/health/live`, `/api/v1/health/ready` |
| Metrics | `GET /api/v1/metrics` |
| Catalog connection | `PUT /api/v1/integrations/{id}/catalog-connection` |
| Catalog sync | `POST /api/v1/integrations/{id}/catalog/sync` |
| Catalog replay | `POST /api/v1/integrations/{id}/catalog/ingestions/{run_id}/replay` |
| Catalog history | `GET /api/v1/integrations/{id}/catalog/ingestions` |
| Catalog products | `GET /api/v1/integrations/{id}/catalog/products` |
| Catalog quarantine | `GET /api/v1/integrations/{id}/catalog/quarantine` |
| Catalog health | `GET /api/v1/integrations/{id}/catalog/health` |

All catalog routes enforce Integration ownership. Partner URLs and credentials are configured on the server, not supplied by API callers.

## Reliability and operational boundaries

A catalog run is reserved in PostgreSQL before partner I/O. A heartbeat renews the lease while sync or replay is active. Final writes require the original lease token and an unexpired lease. Recovery selects expired runs with PostgreSQL `FOR UPDATE SKIP LOCKED`, reconciles audit state, and marks the run failed without retrying the partner or emitting a success event.

The recovery worker runs at startup and then at a configurable interval. Migration `0008_catalog_ingest_lease` adds strict lease constraints. Before applying it, pause and drain catalog sync/replay traffic and stop all pre-migration API writers. Deploy the matching API and worker revisions together.

The partner HTTP timeout is best-effort rather than a hard cancellation guarantee. A slow response-header phase can exceed the configured budget before the client detects the overrun.

## Local development

Requirements: Python 3.12 and Docker Engine with Docker Compose. PostgreSQL 16 and Redis 7 are used by the test suite.

```bash
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(64))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Set the generated values as `JWT_SECRET_KEY` and `WEBHOOK_ENCRYPTION_KEY` in `.env`, then start the services:

```bash
docker compose up --build
```

The API is available at Link: http://localhost:8000 (Link: http://localhost:8000). API documentation is at Link: http://localhost:8000/docs (Link: http://localhost:8000/docs).

To run the API without Docker:

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --reload
```

Run the worker in a separate terminal:

```bash
python -m app.workers.worker
```

## Tests

Run Python tests and lint:

```bash
pip install -r requirements-dev.txt
PYTHONPATH=. pytest -q
PYTHONPATH=. pytest --cov=app --cov-report=term-missing
ruff check app tests
```

Run Java worker tests:

```bash
cd java-worker
mvn --batch-mode --no-transfer-progress verify
```

The GitHub Actions workflow runs Python tests with PostgreSQL and Redis, checks migrations and backfills, runs Ruff, executes a fixed Alpha/Beta catalog simulator benchmark, retains its evidence artifact, validates deployment configuration, and builds the Python and Java runtime images.

## Documentation

- Catalog ingestion contract (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/catalog-ingestion.md)
- Catalog design (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/catalog-ingestion-design.md)
- Catalog operations runbook (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/catalog-ingestion-operations.md)
- Catalog recovery (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/catalog-ingestion-recovery.md)
- Catalog test matrix (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/catalog-ingestion-test-matrix.md)
- Catalog reliability and benchmark evidence (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/catalog-reliability-benchmark.md)
- Testing and CI (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/testing.md)
- Platform operations (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/operations.md)
- Security (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/security.md)
- Delivery leases (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/delivery-leases.md)
- HackerRank ATS implementation case study (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/hackerrank-ats-implementation-case-study.md)
- Java worker (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/java-worker.md)
- Webhook contracts (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/webhook-cross-language-contracts.md)
- Render deployment (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/render-deployment.md)
- Partner adapters (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/partner-adapters.md)
- Product documentation (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/product-management/README.md)

## Deployment status

The repository contains the implementation and automated tests. It does not claim a production deployment, live partner connectivity, production merchant traffic, or a completed operational recovery drill.


## Windows device reliability telemetry

IntegrationHub can receive normalised reports from the companion Windows collector
and compare participating devices by OEM, model, Windows build and installed
driver version.

- Upload: POST /api/v1/device-telemetry/reports using an Integration-scoped X-API-Key.
- Fleet summary: GET /api/v1/integrations/{integration_id}/device-telemetry/fleet-summary.
- Reports are idempotent by integration, device UUID and report UUID.
- The API stores normalised metrics, not raw ETL trace payloads.
- Device UUIDs are random local identifiers, not hardware serial numbers.
- The fleet summary exposes a compatibility matrix and exposure-normalised reliability rates.
- Sample-bounded findings compare a device with matching peers, a hardware/build cohort with the remaining reporting cohorts, and a driver version with devices not reporting that version.
- Findings are investigation candidates, not causal diagnoses.
- Results describe only devices that explicitly upload reports; there is no Microsoft or OEM fleet dataset bundled with this project.

See the companion collector guide in the win-dev-doctor repository for local
Windows collection, WPA-export analysis and controlled power sampling.

Engineering notes:
- [Cohort analysis](docs/device-telemetry-cohort-analysis.md)
- [Architecture decisions](docs/device-telemetry-architecture-decisions.md)
- [QA handoff](docs/device-telemetry-qa-handoff.md)
- [Engineering review outline](docs/device-telemetry-engineering-review.md)
- [Engineering collaboration scenario](docs/device-telemetry-engineering-collaboration-scenario.md)
- [Illustrative performance/power case study](docs/illustrative-performance-power-case.md) (exercise values, not measured results)
