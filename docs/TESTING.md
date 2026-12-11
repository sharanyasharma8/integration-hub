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


PR #12 corrects the custom metrics newline formatter and adds database-derived
catalog series. Account 4 has added a Prometheus parser-level regression and
PostgreSQL reconciliation test, but it is one of the 13 skipped catalog cases
in PR #9's current main-based CI. It has not yet executed.

## Account 4 regression PR evidence

Draft PR #9 adds three PostgreSQL-backed test scenarios:

- `tests/test_api_regressions.py`: API-key lifecycle, integration ownership,
  webhook lifecycle, secret non-disclosure, event idempotency, delivery
  history, manual retry and cross-tenant access boundaries.
- `tests/test_webhook_exhaustion.py`: controlled 503 responses through the
  configured webhook retry limit, verifying `EXHAUSTED` and no extra attempt.

The latest Account 4 PR-head CI run
[48789752951](https://github.com/sharanyasharma8/integration-hub/actions/runs/48789752951)
passed on commit `7485797a47e7b46cdb9c8a3a1a2133c734b6c5b8` with
**92 Python tests**, **13 skipped**, **83% line coverage** and **20 Java
tests**. Ruff, PostgreSQL migration/integration, Docker and Java checks passed.
The 13 skips are the unmerged catalog acceptance cases.

## Catalog domain and adapter test coverage

The canonical catalog model and DTO tests from migration 0006 are on main:
- `tests/catalog/test_catalog_models.py`: PostgreSQL model relationships,
  uniqueness constraints, child cascades and database metadata alignment.
- `tests/catalog/test_catalog_schemas.py`: DTO field-presence semantics,
  explicit null/empty handling, record-level errors, whole-snapshot validation
  and Decimal values.

Account 2's Alpha/Beta adapter, HTTP client and simulator tests are in open
PR #10, not current main. Its source CI run
[48782496379](https://github.com/sharanyasharma8/integration-hub/actions/runs/48782496379)
passed **153 Python tests** (one skipped), **79% coverage** and **20 Java
tests** on source head `a9f2e3dd197498866fdb88b17beb24d81789c29`. The current
PR head `d6c6a50ce2e0b6b8fad591cd4f05d291dd8e3c45` adds a documentation-only
adapter contract update; the adapter source tested by run 48782496379 is
unchanged. PR #10 remains draft and is not merged into main.

## Account 1 integrity correction

Account 1's open PR #11 adds migration `0007_catalog_integrity`, required
external merchant/store snapshot identity fields, composite product ownership
constraints and nullable child availability. Its latest CI run
[48782206991](https://github.com/sharanyasharma8/integration-hub/actions/runs/48782206991)
passed **93 Python tests**, **76% coverage** and **20 Java tests** on head
`5ab27236e0420a37e49dbdf83c197a66d72713fa`. PR #11 is not merged into main.

## Catalog end-to-end and operational acceptance

The real catalog acceptance implementation now exists in:
- `tests/catalog/integration/support.py`: PostgreSQL fixture, authenticated
  FastAPI TestClient, real CatalogIngestionService/adapter registry and
  PartnerHttpClient wired to deterministic HTTPX MockTransport responses.
- `tests/catalog/integration/test_partner_catalog_acceptance.py`: Alpha/Beta
  sync, equivalent canonical entities, partial patch/null/empty, malformed
  records, stale snapshots, timeout/429/503/401, retry exhaustion/replay,
  identity rejection, transaction/outbox rollback and health no-run regression.
- `tests/catalog/operations/test_catalog_metrics_acceptance.py`: Prometheus
  text parser plus PostgreSQL reconciliation for webhook and catalog series.

These modules use pytest `importorskip` guards while the main-based PR #9
branch lacks the unmerged PR #10/12 routes and partner client. That is why all
13 parameter-expanded catalog cases are skipped in run 48789752951. Do not
treat the skips as passing E2E evidence. Once upstream PRs are rebased/merged
into the PR #9 test base, the guards will resolve and tests will execute
against PostgreSQL/Alembic and the real adapter/service code. No fake
application implementation or public network dependency is used.

### Upstream CI gates

- PR #11: run 48782206991 passed 93 Python tests, 76% coverage and 20 Java.
- PR #10 source: run 48782496379 passed 153 Python tests (one skipped), 79%
  coverage and 20 Java. The current PR head adds docs only over that source.
- PR #12 latest head `e27704d5294cc2ec773ca7972b94ffa0589844eb`: run
  [48790136702](https://github.com/sharanyasharma8/integration-hub/actions/runs/48790136702)
  passed 135 Python tests, skipped 4, reported 80% coverage and passed 20
  Java tests. The earlier transaction-failure counter and omitted-child-
  availability regressions now pass. PR #12 remains based on main rather than
  PR #10, so integrated Alpha/Beta tests remain pending.
- PR #12 currently targets main, not PR #10. Rebase it onto PR #10 before
  running the combined Alpha/Beta acceptance matrix.

## Evidence boundaries

A passing CI run proves only the checks run by that workflow. It does not
prove live partner availability, production merchant traffic, Render
deployment, production load behaviour, external receiver correctness, or a
measured operational recovery time. Record controlled manual demonstrations
separately with commit, environment and observed evidence.
