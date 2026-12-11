# Testing

IntegrationHub uses pytest for the Python API/service/catalog persistence and
integration suite, and Maven for the optional Java webhook-delivery worker.
GitHub Actions provisions PostgreSQL 16 and Redis 7 as service containers.
Tests that exercise partner or receiver HTTP should use deterministic
transports or the local simulator, not public internet services.

## Run locally

Requirements: Python 3.12, PostgreSQL 16, Redis 7, and (for Java tests) JDK 21
with Maven.

```bash
pip install -r requirements-dev.txt
alembic upgrade head
PYTHONPATH=. pytest -q
PYTHONPATH=. pytest --cov=app --cov-report=term-missing
ruff check app tests
```

Run the Java worker tests:

```bash
cd java-worker
mvn --batch-mode --no-transfer-progress verify
```

CI applies Alembic migrations, runs Ruff, validates Docker Compose and the
Render Blueprint, builds the production image, runs Python tests with
PostgreSQL/Redis integration dependencies, uploads coverage, applies the
schema for the Java worker and runs Maven verification.

## Current main evidence

- Commit: `5809138b84a2ae964751f12486328513cbecf6ae`
- CI run: [48777963070](https://github.com/sharanyasharma8/integration-hub/actions/runs/48777963070)
- Date: 11 December 2026
- Python: **89 passed**, **76% line coverage**
- Java: **20 passed**
- Ruff and both CI jobs: passed
- PostgreSQL migrations and live integration suite: passed
- Docker/Compose and production image checks: passed

These figures belong only to the exact main commit and run above.


A separate Account 4 source audit identified a Prometheus exposition formatting
defect in the custom database-derived webhook metric lines in
`app/routes/v1/metrics.py` (double-escaped newline delimiters). A parser-level
regression is required after Account 3 corrects the shared metrics
implementation. The current CI passing result does not include that missing
format-parsing assertion.

## Account 4 regression PR evidence

Draft PR #9 adds three PostgreSQL-backed test scenarios:

- `tests/test_api_regressions.py`: API-key lifecycle, integration ownership,
  webhook lifecycle, secret non-disclosure, event idempotency, delivery
  history, manual retry and cross-tenant access boundaries.
- `tests/test_webhook_exhaustion.py`: controlled 503 responses through the
  configured webhook retry limit, verifying `EXHAUSTED` and no extra attempt.

The latest Account 4 PR-head CI run
[48782116096](https://github.com/sharanyasharma8/integration-hub/actions/runs/48782116096)
passed on commit `445b4f0bb6ab42494862c798d600293e23e1fd29` with
**92 Python tests**, **83% line coverage** and **20 Java tests**. Ruff,
PostgreSQL migration/integration, Docker and Java worker checks passed.
These are branch results and are not yet part of main.

## Catalog domain and adapter test coverage

The canonical catalog model and DTO tests from migration 0006 are on main:
- `tests/catalog/test_catalog_models.py`: PostgreSQL model relationships,
  uniqueness constraints, child cascades and database metadata alignment.
- `tests/catalog/test_catalog_schemas.py`: DTO field-presence semantics,
  explicit null/empty handling, record-level errors, whole-snapshot validation
  and Decimal values.

Account 2's Alpha/Beta adapter, HTTP client and simulator tests are in draft
PR #10, not current main. Its source CI run
[48782496379](https://github.com/sharanyasharma8/integration-hub/actions/runs/48782496379)
passed **153 Python tests** (one skipped), **79% coverage** and **20 Java
tests** on source head \`a9f2e3dd197498866fdb88b17beb24d81789c29\`. The current
PR head \`d6c6a50ce2e0b6b8fad591cd4f05d291dd8e3c45\` adds a documentation-only
adapter contract update; the adapter source tested by run 48782496379 is
unchanged. PR #10 remains draft and is not merged into main.

## Account 1 integrity correction

Account 1's open PR #11 adds migration \`0007_catalog_integrity\`, required
external merchant/store snapshot identity fields, composite product ownership
constraints and nullable child availability. Its latest CI run
[48782206991](https://github.com/sharanyasharma8/integration-hub/actions/runs/48782206991)
passed **93 Python tests**, **76% coverage** and **20 Java tests** on head
\`5ab27236e0420a37e49dbdf83c197a66d72713fa\`. PR #11 is not merged into main.

## Catalog end-to-end test boundary

Catalog integration tests belong in `tests/catalog/integration/` and
operational metric reconciliation tests in `tests/catalog/operations/`.
The catalog schema and canonical DTO are merged, but the ingestion
orchestration, API/worker entrypoint, retry/replay workflow and catalog
metrics are not yet on main. Do not add guessed imports, fake services or
mock-only tests to make an unfinished workflow appear accepted.

When Account 3 integrates the workflow, the acceptance suite must use the real
FastAPI app, SQLAlchemy persistence and Alembic-created PostgreSQL schema.
Partner responses should be supplied by the local simulators or deterministic
HTTP transports. Tests must assert persisted catalog rows, per-record
outcomes, run history and metric/database agreement.

## Evidence boundaries

A passing CI run proves only the checks run by that workflow. It does not
prove live partner availability, production merchant traffic, Render
deployment, production load behaviour, external receiver correctness, or a
measured operational recovery time. Record controlled manual demonstrations
separately with commit, environment and observed evidence.
