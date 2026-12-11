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

- Commit: `c87bac887126ca00306c257a31c06d4565639bf1`
- CI run: [48794032806](https://github.com/sharanyasharma8/integration-hub/actions/runs/48794032806)
- Date: 11 December 2026
- Python: **171 passed**, **79% repository line coverage**
- Java: **20 passed**
- Ruff and both CI jobs: passed
- PostgreSQL migration and integration checks: passed
- Docker/Compose and production image checks: passed

Current main contains catalog domain migrations 0006/0007, the corrected
canonical identity and availability contract, Alpha/Beta adapters, the
one-shot partner HTTP client and deterministic development simulators.
Catalog ingestion routes and orchestration remain in PR #12 until merged.

## Integrated catalog implementation evidence

Account 3's current head
`e540f5e7993f959872b8daeccf7d5859e228b5ac` is based on PR #13. PR #13 CI
run 48802582146 passed 178 Python tests, 79% coverage, 20 Java tests, Ruff
and both workflow jobs.

The integrated Account 4 PR #9 code/test head
`66d9880de681ee04990748e94db1264557ba9679` is based on that PR #12 head.
CI run [48802872716](https://github.com/sharanyasharma8/integration-hub/actions/runs/48802872716)
passed **299 Python tests**, **86% repository coverage**, **0 skipped tests**
and all **20 Java-worker tests**. Ruff, Python compilation, PostgreSQL
migrations/integration, Docker validation and both workflow jobs passed.
PR #9 has since advanced through four documentation-only commits to
`d33af8bc9c38c2477fd111b15b35fe86497a8312`; the exact current head has not
yet been rerun through CI.

The integrated PR #12 branch includes:
- Real Alpha/Beta adapter + HTTP-client + PostgreSQL ingestion tests.
- Nullable nested child availability and nested modifier option presence.
- Bounded request deadlines, retry/replay and Retry-After deferral.
- Atomic catalog/outbox commit and failed-run audit handling.
- Catalog Prometheus metrics and parser regression for its formatter.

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
