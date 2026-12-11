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

**Current execution boundary:** the test is guarded while PR #9's main-based
branch does not contain PR #12's metrics route/service and PR #10's adapters.
It is one of the 13 skipped cases in PR #9 CI run 48787872314 and has not
produced a parser/reconciliation pass. PR #12 contains the newline-format fix
and low-cardinality metrics, but its latest CI is not green and it is not
integrated with PR #10. Do not call operations accepted until the integrated
test executes and passes.
