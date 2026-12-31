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

## Main CI

The main workflow runs the Python suite against PostgreSQL and Redis, applies Alembic migrations and backfills, checks Ruff and deployment configuration, builds the production image, and runs the Java worker tests and image build. The latest validated suite passed 315 Python tests at 86% coverage and 20 Java tests with no failures or skips.

## Agent and RAG evaluation

The dedicated Agent Evaluation workflow runs for pull requests and pushes to
main when agent/RAG code, prompts, the evaluation dataset, model registry, or
relevant dependencies change. Updating a model version in
`evals/models.json` triggers the complete configured dataset and compares
results with that model key's approved baseline. Regressions fail the workflow.

Run the evaluation locally with:

```bash
PYTHONPATH=. pytest -q tests/evaluation
python -m evals.runner --config evals/models.json --output-dir artifacts/agent-evaluations
```

Results are stored by model key, model version, and run ID, then uploaded as a
workflow artifact retained for 90 days. This runner is provider-neutral. A real
model evaluation requires a registered adapter, a reviewed non-empty dataset,
a model entry, provider credentials where needed, and an explicitly approved
baseline. See [Agent and RAG evaluation](agent-evaluation.md).

## Abandoned-run recovery

Main now includes migration 0008, database-backed lease tokens/expiry, a
heartbeat for live sync/replay requests, fencing on product/failure
finalization, PostgreSQL SKIP LOCKED recovery, audit reconciliation, a
recovery CLI, a periodic sweep in the existing RQ worker, and a
database-derived recovery metric.

The PostgreSQL tests cover expiry, live heartbeat renewal, fencing after
recovery, concurrent recovery workers, partial/missing audit reconciliation,
idempotency reuse, false completion-outbox prevention, dry-run and transaction
rollback. The main CI workflow covers lease expiry, heartbeat renewal, fencing, concurrent recovery, audit reconciliation, transaction rollback, scheduler behaviour, migration backfill, and Prometheus metric parsing.

## Integration and API tests

The integration suite exercises the FastAPI application with PostgreSQL, deterministic Alpha/Beta partner responses, and controlled HTTP transports. It covers authentication and ownership, catalog sync and replay, data-quality handling, outbox transaction boundaries, metrics, and health responses.

Required application modules are imported directly, so missing dependencies fail the suite instead of silently skipping coverage. Alpha/Beta end-to-end, Retry-After, outbox, transaction-failure, empty-history health, and Prometheus/database-reconciliation tests run in CI.

The local demo setup script requires an existing owner's JWT and now refuses
non-loopback API origins. It does not configure production partners or claim
live partner connectivity.

## Evidence boundaries

A passing CI run proves only the checks run by that workflow. It does not
prove live partner availability, production merchant traffic, Render
deployment, production load behaviour, external receiver correctness, or a
measured operational recovery time. Record controlled manual demonstrations
separately with commit, environment and observed evidence.
