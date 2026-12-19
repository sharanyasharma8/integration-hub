# IntegrationHub catalog simulator benchmark

**Evidence date:** 19 December 2026  
**GitHub Actions main-branch run:** [50485196018](https://github.com/sharanyasharma8/integration-hub/actions/runs/50485196018)  
**Benchmark source commit:** `0b3db3c320666d48069dd132f4dbe4c315633994`  
**Artifact:** [catalog-simulator-benchmark.zip](https://github.com/sharanyasharma8/integration-hub/actions/runs/50485196018/artifacts/17308547036)  
**Evidence type:** GitHub-hosted CI runner with local Alpha and Beta simulators. This is not production traffic.

## Fixed workload matrix and results

| Partner | Sync requests | Client concurrency | API p50 | API p95 | Successful records / second | Records accepted |
|---|---:|---:|---:|---:|---:|---:|
| Alpha | 10 | 1 | 42.11 ms | 81.65 ms | 59.80 | 30 / 30 |
| Alpha | 20 | 4 | 130.07 ms | 175.90 ms | 85.35 | 60 / 60 |
| Beta | 10 | 1 | 39.81 ms | 44.59 ms | 73.56 | 30 / 30 |
| Beta | 20 | 4 | 123.84 ms | 168.53 ms | 87.95 | 60 / 60 |

Across all four workloads, 60 sync requests received 180 fixture records and accepted all 180. HTTP failures, failed runs, completed-with-errors runs, rejected/quarantined records, skipped records, failed records, and partner retries were all zero.

## Environment and database observations

- Python 3.12.16 on a Linux GitHub-hosted runner with 4 reported CPUs.
- One Uvicorn API process and zero RQ workers. Catalog sync is invoked synchronously by the API route; client concurrency is not worker concurrency.
- PostgreSQL 16.16.
- Read-only `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` plans were captured for the higher-concurrency Alpha and Beta workloads.
- The harness recorded before/after API RSS and CPU-time samples. These are process snapshots, not peak resource measurements.

The same post-merge CI run completed successfully with Ruff clean, **327 Python tests passed**, **86% Python coverage**, **20 Java worker tests passed**, migration/backfill verification, Docker/Compose validation, and Python/Java runtime image builds.

## Interpretation

The run demonstrates that both local adapters completed the predeclared small simulator workload without ingestion errors in this isolated CI environment. Under client concurrency four, observed API p95 was 175.90 ms for Alpha and 168.53 ms for Beta. Successful record throughput was 85.35 and 87.95 records/second respectively.

These values are descriptive observations from one CI runner and one small PostgreSQL database. They are not a production service-level objective, a capacity guarantee, a developer-workstation benchmark, or evidence of live partner performance. The local simulator fixtures are deterministic. Process-kill recovery timing was not measured by this benchmark; the separate fresh-session recovery regression test covers durable recovery across a new database session.

Webhook delivery semantics remain at least once, not exactly once.
