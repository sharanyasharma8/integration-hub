# Catalog operational verification tests

`test_catalog_metrics_acceptance.py` scrapes the real
`GET /api/v1/metrics` endpoint using a FastAPI TestClient, parses the complete
Prometheus exposition with
`prometheus_client.parser.text_string_to_metric_families`, then reconciles
database-derived catalog and webhook samples to PostgreSQL rows created by
controlled ingestion runs.

It verifies:

- Run counts by partner/status.
- Per-record counts by partner/outcome.
- Persisted partner retry totals and rejected-record counts.
- Unmapped category counts.
- Webhook delivery status, retry-attempt and average-duration series.
- Metric labels do not contain high-cardinality IDs.
- The exposition parses with database-derived series present.

Partner responses use deterministic HTTPX MockTransport responses. The test
does not contact public partner endpoints and does not inject metric values
from mocks; database-backed series are reconciled against persisted rows.

## Execution evidence and boundary

The test directly imports the integrated catalog routes, models and shared
acceptance support. It does not use `pytest.importorskip` to skip missing
application modules.

The integrated PR #9 run
[48802872716](https://github.com/sharanyasharma8/integration-hub/actions/runs/48802872716)
passed the Prometheus parser and PostgreSQL reconciliation test as part of
299 Python tests, with zero skips and 86% repository coverage. Both CI jobs
passed.

The run validated code/test head
`66d9880de681ee04990748e94db1264557ba9679`. Current PR #9 head
`565007510cac94f1f67d2aa2ba6efb5a09a7d906` adds documentation-only commits
after that tested code/test head, so a fresh CI run is still required for the
exact current head. PR #12 and PR #13 remain unmerged; this is feature-branch
evidence, not proof that catalog metrics are available on `main` or in
production.
