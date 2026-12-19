# Local catalog reliability and performance evidence

## Current baseline

The main branch already contains PostgreSQL-backed regression coverage for webhook idempotency, duplicate catalog inputs, concurrent catalog reservations and recovery, lease fencing, bounded retries, malformed-record quarantine, retry exhaustion, replay idempotency, and database transaction rollback. Do not duplicate these cases without identifying a distinct uncovered failure boundary.

The existing Alpha and Beta partner simulators are deterministic local fixtures. They are not live partner systems. The CI suite and local simulator tests do not establish production reliability or production performance.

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

The test suite includes a session-boundary recovery regression for this lifecycle. The manual CLI drill remains separate runtime evidence.

## Evidence boundaries

- Simulator tests are deterministic local integration tests, not partner certification.
- PostgreSQL query plans are from the benchmark database and its current data volume only.
- p50/p95 values are local observations, not service-level objectives.
- A recovery drill in an isolated database is not a production incident-response exercise.
- Webhook delivery remains at least once, not exactly once.
