# Catalog operational verification tests

The current main branch has catalog persistence entities and run/record
outcome columns, but catalog workflow/metrics instrumentation is not yet
integrated. Account 3 owns the existing shared Prometheus integration point;
do not add duplicate registries or alter that shared implementation in this
test lane.

After the workflow and metrics are merged, tests here must use controlled
ingestion outcomes and compare Prometheus deltas with PostgreSQL facts:
- partner HTTP request count, latency and outcome status class;
- ingestion-run count and terminal outcome by partner;
- created/updated/unchanged/rejected/failed/skipped product-record outcomes;
- retry attempts, exhaustion and ingestion duration;
- unmapped category observations where meaningful.

Labels must remain low-cardinality (partner type, status class, ingestion
outcome). Never use product IDs, merchant IDs, store IDs, run IDs or raw error
messages as labels. Keep existing HTTP, webhook queue and delivery metrics
intact.

These checks are blocked until Account 3's metric names, lifecycle hooks and
ingestion transaction semantics are available. Do not assert invented metric
names or derive counters from test mocks alone.
