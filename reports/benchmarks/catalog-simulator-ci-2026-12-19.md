# IntegrationHub catalog simulator benchmark

**Evidence date:** 19 December 2026  
**GitHub Actions run:** [50484793455](https://github.com/sharanyasharma8/integration-hub/actions/runs/50484793455)  
**Benchmark source commit:** `dec0afdfe0642a338da87ec4878a80621b6f36d9`  
**Artifact:** [catalog-simulator-benchmark.zip](https://github.com/sharanyasharma8/integration-hub/actions/runs/50484793455/artifacts/17307999079)  
**Evidence type:** GitHub-hosted CI runner with local Alpha and Beta simulators. This is not production traffic.

## Fixed workload matrix and results

| Partner | Sync requests | Client concurrency | API p50 | API p95 | Successful records / second | Records accepted |
|---|---:|---:|---:|---:|---:|---:|
| Alpha | 10 | 1 | 41.52 ms | 78.43 ms | 61.87 | 30 / 30 |
| Alpha | 20 | 4 | 129.14 ms | 178.11 ms | 86.07 | 60 / 60 |
| Beta | 10 | 1 | 41.61 ms | 46.86 ms | 70.99 | 30 / 30 |
| Beta | 20 | 4 | 123.03 ms | 167.85 ms | 89.09 | 60 / 60 |

Across all four workloads, 60 sync requests received 180 fixture records and accepted all 180. HTTP failures, failed runs, completed-with-errors runs, rejected/quarantined records, skipped records, failed records, and partner retries were all zero.

## Environment and database observations

- Python 3.12.16 on a Linux GitHub-hosted runner with 4 reported CPUs.
- One Uvicorn API process and zero RQ workers. Catalog sync is invoked synchronously by the API route; client concurrency is not worker concurrency.
- PostgreSQL 16.16.
- Read-only `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` plans were captured for the higher-concurrency Alpha and Beta workloads.
- The harness recorded before/after API RSS and CPU-time samples. These are process snapshots, not peak resource measurements.

## Interpretation

The run demonstrates that both local adapters completed the predeclared small simulator workload without ingestion errors in this isolated CI environment. Under client concurrency four, observed API p95 was 178.11 ms for Alpha and 167.85 ms for Beta. Successful record throughput was 86.07 and 89.09 records/second respectively.

These values are descriptive observations from one CI runner and one small PostgreSQL database. They are not a production service-level objective, a capacity guarantee, a developer-workstation benchmark, or evidence of live partner performance. The local simulator fixtures are deterministic. Process-kill recovery timing was not measured by this benchmark; the separate fresh-session recovery regression test covers durable recovery across a new database session.

Webhook delivery semantics remain at least once, not exactly once.
