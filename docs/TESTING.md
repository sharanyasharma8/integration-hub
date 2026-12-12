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

- Latest code-bearing commit with full CI validation: `c8cfc86ea3f2aa0c7c334a917b7bcfbb0a4dc205`.
- Current main HEAD (documentation-only follow-up): `b958c73809f13aafd624b794d88f7c85a5e71156`.
- PR #13 timeout follow-up is merged; exact-head CI
  [48825207876](https://github.com/sharanyasharma8/integration-hub/actions/runs/48825207876)
  passed both configured workflow jobs.
- PR #12 ingestion engine is merged; exact retargeted candidate CI
  [48825886331](https://github.com/sharanyasharma8/integration-hub/actions/runs/48825886331)
  passed 254 Python tests, 82% repository coverage, Ruff, PostgreSQL,
  Docker checks, 20 Java tests and the Java runtime image build.
- PR #9 acceptance and operations layer is merged; exact-head CI
  [48826983781](https://github.com/sharanyasharma8/integration-hub/actions/runs/48826983781)
  passed 303 Python tests, 86% coverage, zero skips, Ruff, PostgreSQL,
  Docker checks, 20 Java tests and the Java runtime image build.
- Current-main CI [48977052423](https://github.com/sharanyasharma8/integration-hub/actions/runs/48977052423)
  passed 315 Python tests at 86% coverage, Ruff, PostgreSQL migration/backfill,
  Docker checks, and 20 Java tests with zero failures/errors/skips plus the
  Java runtime image build. It includes the Prometheus parser, migration
  grace-lease backfill, structured scheduler-log, and embedded-Alembic logger
  regressions. Earlier mainline run 48972781170 also passed the parser-level
  recovered-run gauge correction.

Main contains the catalog domain/migrations 0006/0007/0008, Alpha/Beta
adapters, best-effort partner timeout support, catalog routes and orchestration,
PostgreSQL persistence/audit, retry/replay, outbox integration, lease-backed
abandoned-run recovery, catalog metrics and end-to-end acceptance.

## Abandoned-run recovery (merged in PR #15)

Main now includes migration 0008, database-backed lease tokens/expiry, a
heartbeat for live sync/replay requests, fencing on product/failure
finalization, PostgreSQL SKIP LOCKED recovery, audit reconciliation, a
controlled CLI, a periodic sweep in the existing RQ worker, and a
database-derived recovery metric.

The PostgreSQL tests cover expiry, live heartbeat renewal, fencing after
recovery, concurrent recovery workers, partial/missing audit reconciliation,
idempotency reuse, false completion-outbox prevention, dry-run and transaction
rollback. Exact-head PR CI run 48969093285 passed 314 Python tests with 86%
coverage, Ruff, PostgreSQL and Docker checks, plus 20 Java tests with zero
failures/errors/skips. The post-merge Prometheus gauge correction and parser
regression passed on current main in CI run 48972781170 (314 Python tests,
86% coverage and 20 Java tests). The additional migration-backfill,
structured scheduler-observability and embedded-Alembic logger regressions
all passed in current-main CI run 48977052423.
The squash merge is main commit
`f096bbc98794c52210972af04ffc5bf439e18a2a`.

## Account 4 integrated acceptance

PR #9 now contains an integrated branch with the PR #12 ingestion code,
merged PR #10 partner implementation, PostgreSQL acceptance support, metrics
reconciliation, demo setup and API/webhook regressions.

The catalog acceptance modules no longer use `pytest.importorskip` guards
for required application modules. The merged PR #9 exact-head CI run 48826983781 passed with no skipped tests. Its
new Alpha/Beta end-to-end, Retry-After, outbox, transaction-failure, no-run
health and Prometheus/database-reconciliation tests are included in the 303
passing Python tests.

The local demo setup script requires an existing owner's JWT and now refuses
non-loopback API origins. It does not configure production partners or claim
live partner connectivity.

## Evidence boundaries

A passing CI run proves only the checks run by that workflow. It does not
prove live partner availability, production merchant traffic, Render
deployment, production load behaviour, external receiver correctness, or a
measured operational recovery time. Record controlled manual demonstrations
separately with commit, environment and observed evidence.
