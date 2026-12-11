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

PR #13's current head is
`35352acab04a9928856e6a52a7d49e77675d7796`. Its CI run
[48824800349](https://github.com/sharanyasharma8/integration-hub/actions/runs/48824800349)
is in progress. Previous head `b907b47714464c8cf5db79832b0ecdb711d19942`
passed CI run 48813946549 (181 Python tests, 79% coverage, 20 Java tests),
but a follow-up review identified incomplete request-budget coverage before
response headers. The current revisions narrow the documented guarantee and
add a trickling-header regression. PR #13 still needs exact-head CI and
independent review.
PR #12 is based on an earlier PR #13 head and still needs dependency alignment.

The integrated Account 4 PR #9 code/test head
`66d9880de681ee04990748e94db1264557ba9679` is based on that PR #12 head.
CI run [48802872716](https://github.com/sharanyasharma8/integration-hub/actions/runs/48802872716)
passed **299 Python tests**, **86% repository coverage**, **0 skipped tests**
and all **20 Java-worker tests**. Ruff, Python compilation, PostgreSQL
migrations/integration, Docker validation and both workflow jobs passed.
Documentation-only commits have since advanced PR #9 beyond that tested
code/test head; the exact current head has not yet been rerun through CI.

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
