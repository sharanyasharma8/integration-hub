# Catalog acceptance integration tests

This directory now contains executable acceptance tests and shared support.
They target the actual Account 3 PR #12 route/service contracts and Account 2
PR #10 Alpha/Beta adapters, not a mock application.

`support.py` builds the actual FastAPI application and
`CatalogIngestionService`, leaves the default Alpha/Beta adapter registry in
place, and injects a real `PartnerHttpClient` with HTTPX `MockTransport`.
Partner replies are deterministic; no internet services are contacted.
PostgreSQL rows use the repository's SQLAlchemy models and the Alembic schema
provisioned by CI.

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

**Current execution boundary:** PR #9 is based on main, which does not contain
Account 3's catalog routes or Account 2's partner client. The module uses
`pytest.importorskip` for those dependencies; it skips rather than
substituting a fake service. In PR #9 CI run 48787872314 these cases account
for 12 of the 13 skipped cases (the remaining case is the metrics parser
test). They must execute after PR #11 -> PR #10 -> PR #12 are in the same
merged/test base. The health regression is expected to fail until Account 3
fixes its empty-history `get_catalog_health` path.
