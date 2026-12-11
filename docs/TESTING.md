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

- Latest observed main commit: 39868350158d1eb650e63e03ac2c0725edf20276
- PR #13 partner timeout follow-up is merged; exact-head CI
  [48825207876](https://github.com/sharanyasharma8/integration-hub/actions/runs/48825207876)
  passed both configured workflow jobs.
- PR #12 catalog ingestion engine is merged; exact retargeted candidate CI
  [48825886331](https://github.com/sharanyasharma8/integration-hub/actions/runs/48825886331)
  passed 254 Python tests, 82% repository coverage, Ruff,
  PostgreSQL migrations/integration, Docker checks, 20 Java tests and
  the Java runtime image build.
- The main platform baseline CI 48794032806 passed 171 Python tests,
  79% coverage and 20 Java tests before catalog ingestion was integrated.

Main now contains catalog domain migrations 0006/0007, Alpha/Beta adapters,
the best-effort partner timeout behaviour, catalog ingestion routes and
orchestration, PostgreSQL persistence/audit, retry/replay, outbox integration
and catalog metrics.

## Integrated catalog implementation evidence

PR #9 contains the expanded Account 4 acceptance, operational regressions,
demo setup security tests and documentation. Its historical combined
code/test head passed
[CI run 48802872716](https://github.com/sharanyasharma8/integration-hub/actions/runs/48802872716):
299 Python tests, 86% repository coverage, zero skipped tests and
20 Java-worker tests. Ruff, Python compilation, PostgreSQL integration,
Docker validation and both workflow jobs passed.

The branch has since been reconciled onto the post-PR-12 mainline. Its
current retargeted candidate is newer than the historical tested code/test
head, so the 299-test result is not validation of the exact candidate.
Fresh exact-head CI remains required before PR #9 can be merged.

The merged PR #12 implementation includes:
- Real Alpha/Beta adapters, HTTP client, ingestion service and PostgreSQL persistence.
- Nullable nested child availability and nested modifier-option presence.
- Bounded retries, Retry-After deferral and replay.
- Atomic catalog/outbox commit and failed-run audit handling.
- Catalog Prometheus metrics and parser/database reconciliation acceptance.

The separate catalog abandoned-run recovery mechanism is not yet implemented.
A durable reservation can survive process death in processing; replay only
accepts terminal runs. No PostgreSQL recovery/concurrency test or recovery
command is claimed.
## Account 4 integrated acceptance

PR #9 now contains an integrated branch with the PR #12 ingestion code,
merged PR #10 partner implementation, PostgreSQL acceptance support, metrics
reconciliation, demo setup and API/webhook regressions.

The catalog acceptance modules no longer use `pytest.importorskip` guards
for required application modules. The combined PR #9 CI run 48802872716 has passed with no skipped tests. Its
new Alpha/Beta end-to-end, Retry-After, outbox, transaction-failure, no-run
health and Prometheus/database-reconciliation tests are included in the 299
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
