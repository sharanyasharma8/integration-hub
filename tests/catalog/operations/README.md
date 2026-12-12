# Catalog metrics tests

`test_catalog_metrics_acceptance.py` requests
`GET /api/v1/metrics` through a FastAPI TestClient, parses the Prometheus
exposition with `prometheus_client.parser.text_string_to_metric_families`,
and reconciles database-derived catalog and webhook metrics with PostgreSQL.

The test covers:

- Run counts by partner and status.
- Record counts by partner and outcome.
- Persisted retry totals and rejected-record counts.
- Unmapped category counts.
- Webhook delivery status, retry attempts and average duration.
- Bounded metric labels.
- Valid HELP/TYPE metadata and exposition formatting.
- The abandoned-run recovery gauge and its value from persisted runs.

Partner responses use deterministic HTTPX `MockTransport` responses. Metric
values are derived from database state rather than injected by mocks. The test
does not contact public partner endpoints.

The test imports the application modules directly; missing modules fail the
test rather than triggering a skip. Passing this test validates metric
formatting and database reconciliation, not a production monitoring setup or
production deployment.
