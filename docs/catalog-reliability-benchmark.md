# Local catalog reliability and performance evidence

## Current baseline

The main branch already contains PostgreSQL-backed regression coverage for webhook idempotency, duplicate catalog inputs, concurrent catalog reservations and recovery, lease fencing, bounded retries, malformed-record quarantine, retry exhaustion, replay idempotency, and database transaction rollback. Do not duplicate these cases without identifying a distinct uncovered failure boundary.

The existing Alpha and Beta partner simulators are deterministic local fixtures. They are not live partner systems. The CI suite and local simulator tests do not establish production reliability or production performance.

## CI-run Alpha/Beta simulator benchmark

The CI workflow runs a fixed workload matrix against the repository's own Alpha/Beta simulator and isolated PostgreSQL service. The matrix is 10 requests at concurrency 1 and 20 requests at concurrency 4 for each adapter. Results are uploaded as the `catalog-simulator-benchmark` artifact and summarised in `summary.json` and `summary.md`.

The artifact records API p50/p95 latency, total duration, successful/failed/degraded run counts, record throughput, retries and quarantine rate, CPU/platform/host memory information, API process count, before/after API RSS and CPU-time samples, PostgreSQL version and read-only query plans. The database is an ephemeral CI database and temporary user/catalog rows are deleted after each run.

This supplies reproducible CI-runner simulator measurements, not a developer-workstation benchmark or production traffic. The CI runner uses one API process and zero RQ workers because catalog sync is invoked synchronously by the API route.

## Recorded CI evidence

The fixed CI workload completed on 19 December 2026 on the default branch. The exact results, workload matrix, run/commit references and interpretation limits are recorded in [the dated benchmark report](../reports/benchmarks/catalog-simulator-ci-2026-12-19.md). The six-file JSON/Markdown artifact is attached to [latest main-branch GitHub Actions run 50485500930](https://github.com/sharanyasharma8/integration-hub/actions/runs/50485500930).

## Repeatable local API benchmark

The benchmark script is intentionally restricted to loopback API origins. Configure a local IntegrationHub instance and its Alpha/Beta simulator URLs, create or reuse an integration, merchant and store, and obtain an owner access token. Run the existing demo setup helper first if those rows are not present.

Set the token without writing it to a file:

~~~bash
export INTEGRATIONHUB_ACCESS_TOKEN="..."
~~~

Run one controlled baseline and then repeat with a predeclared request/concurrency matrix:

~~~bash
python scripts/benchmark_catalog_ingestion.py \
  --api-url http://127.0.0.1:8000 \
  --integration-id UUID \
  --merchant-id UUID \
  --store-id UUID \
  --partner-type alpha \
  --requests 10 \
  --concurrency 1 \
  --output artifacts/catalog-benchmark-alpha-10x1.json

python scripts/benchmark_catalog_ingestion.py \
  --api-url http://127.0.0.1:8000 \
  --integration-id UUID \
  --merchant-id UUID \
  --store-id UUID \
  --partner-type alpha \
  --requests 50 \
  --concurrency 4 \
  --api-worker-count 2 \
  --rq-worker-count 1 \
  --output artifacts/catalog-benchmark-alpha-50x4.json \
  --include-db-diagnostics
~~~

Repeat for Beta, and select the matrix before inspecting results. The runner records p50/p95 API latency, total elapsed time, received and successful records per second, successful/failed/degraded runs, retries, quarantine rate, client concurrency, Python/platform/CPU and memory metadata, configured API/RQ worker counts, and (when enabled) PostgreSQL version and read-only EXPLAIN ANALYZE plans. Worker counts are supplied as run metadata; the script does not claim to auto-detect them.

The benchmark issues unique idempotency keys. It does not retry failed API requests on the caller side, and it stores only response status and aggregate counts, not raw partner payloads or the access token. A failed HTTP call remains a failure in the result.

Client concurrency is not the same as RQ worker count: catalog sync is executed synchronously by the API route. Do not interpret these measurements as webhook worker throughput. Run the benchmark against a local simulator only and record machine, database, API process and concurrency settings alongside each result.

## Recovery drill

Do not add a public endpoint to create abandoned runs. Use an isolated test database and the existing service-level fixture to create a processing run with an expired database lease, commit it, and close the original session. Invoke the existing recovery CLI from a fresh process:

~~~bash
time python scripts/recover_abandoned_catalog_runs.py --limit 10
~~~

Then reconnect through a new database session and verify the run is failed, lease token and expiry are cleared, partial audit rows have terminal outcomes, and no partner retry or completion outbox event was emitted. Record the wall-clock duration and row counts. Repeat with a dry run first. Never perform this drill against production or a database containing customer records.

The CI workflow also runs `scripts/run_catalog_recovery_process_drill.py` against its ephemeral PostgreSQL service. It commits a synthetic processing run, starts a separate child process that locks the durable run row, kills that process, then runs the recovery CLI first in dry-run mode and then for real. A fresh database session verifies terminal failure, cleared lease fields, reconciled audit rows, no partner retry and no completion webhook delivery. The machine-readable result is uploaded as the `catalog-recovery-process-drill` artifact.

This is a literal process-termination/lock-release and recovery-CLI exercise, but it is not a kill of a live partner HTTP request or a production worker. The manual CLI drill remains useful as a separate operator exercise.

## Evidence boundaries

- Simulator tests are deterministic local integration tests, not partner certification.
- PostgreSQL query plans are from the benchmark database and its current data volume only.
- p50/p95 values are local observations, not service-level objectives.
- A recovery drill in an isolated database is not a production incident-response exercise.
- Webhook delivery remains at least once, not exactly once.
