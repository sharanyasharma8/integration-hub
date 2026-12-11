# Catalog acceptance integration tests

This directory contains executable acceptance tests and shared support for
the catalog ingestion workflow. The tests target the actual PR #12
FastAPI routes and `CatalogIngestionService`, together with the merged PR
#10 Alpha/Beta adapters. They do not substitute a fake application service.

`support.py` builds the real FastAPI application, leaves the default
Alpha/Beta adapter registry in place, and injects a real
`PartnerHttpClient` using HTTPX `MockTransport`. Only partner HTTP replies
are deterministic; the tests use PostgreSQL rows and the Alembic-provisioned
schema. No public partner endpoint is contacted.

Acceptance cases in `test_partner_catalog_acceptance.py` cover:

- Alpha flat `alpha-v1` and Beta nested `beta-v2` full syncs, nested
  variants/modifiers, API history/detail and idempotency.
- Equivalent Alpha/Beta fixture records creating equivalent canonical fields.
- Partial updates, omitted-field preservation, explicit null/empty behaviour.
- Mixed malformed/valid records, quarantine and stale snapshot protection.
- Timeout, HTTP 429, HTTP 503, terminal HTTP 401, retry exhaustion and replay.
- Merchant/store identity mismatch rejection before catalog writes.
- Product/run/outbox rollback on final transaction failure.
- The no-run catalog health route regression.

## Execution evidence and boundary

The required application imports are direct imports. These acceptance tests
do not use `pytest.importorskip` to hide missing application modules.
The integrated PR #9 run
[48802872716](https://github.com/sharanyasharma8/integration-hub/actions/runs/48802872716)
passed the integrated suite with 299 Python tests, zero skips and 86%
repository coverage; both CI jobs passed, including all 20 Java-worker tests.

That run validated code/test head
`66d9880de681ee04990748e94db1264557ba9679`. The current PR #9 head is
`565007510cac94f1f67d2aa2ba6efb5a09a7d906`, with documentation-only commits
after the tested code/test head. The current exact head still requires a fresh
CI run. PR #12 and PR #13 also remain unmerged, so this evidence is for the
integrated feature branch, not current `main` or a production deployment.
