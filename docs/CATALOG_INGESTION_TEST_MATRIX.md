# Catalog ingestion and platform test matrix

## Evidence policy

Current `main` commit:
`5809138b84a2ae964751f12486328513cbecf6ae`.

Current main CI:
[Run 48777963070](https://github.com/sharanyasharma8/integration-hub/actions/runs/48777963070),
11 December 2026. The run passed **89 Python tests**, **76% Python line
coverage**, and **20 Java tests**. These results describe that exact main
commit and run.

Account 4's refreshed branch is based on current main:
[PR #9 CI run 48779471231](https://github.com/sharanyasharma8/integration-hub/actions/runs/48779471231)
passed on commit `4704530c4178367ea75455cb764a04c2f05e2d15` with
**92 Python tests**, **83% Python line coverage**, and **20 Java tests**.
Both Python/PostgreSQL and Java worker jobs passed. This is branch evidence;
the Account 4 changes have not yet merged into main.

Account 2 adapter branch:
[PR #10 CI run 48778868363](https://github.com/sharanyasharma8/integration-hub/actions/runs/48778868363)
passed **136 Python tests**, **78% Python line coverage** and **20 Java
tests** on head `d8348f38b2eb3a88138da85374dd0284acf700a8`. PR #10 is open
and ready for review; its adapter files are not part of current `main`.

A test is not marked integrated on main merely because a related draft PR
passes CI.

## Tests present and passing on current main

| Requirement / behaviour | Test path | Test type | Evidence |
|---|---|---|---|
| Catalog merchant/store/product relationship, JSONB and timestamps | `tests/catalog/test_catalog_models.py::test_catalog_entities_relationships_decimal_jsonb_and_timestamps` | PostgreSQL integration | Main CI 48777963070 |
| External IDs unique within merchant/store/integration scopes | `tests/catalog/test_catalog_models.py::test_external_identifiers_are_unique_only_within_their_parent_scope` | PostgreSQL integration | Main CI 48777963070 |
| Variant, modifier and catalog-connection uniqueness | `tests/catalog/test_catalog_models.py::test_variant_modifier_and_catalog_connection_uniqueness_constraints` | PostgreSQL integration | Main CI 48777963070 |
| Child cascade and model/schema metadata alignment | `tests/catalog/test_catalog_models.py::test_product_children_cascade_and_database_metadata_matches_models` | PostgreSQL integration | Main CI 48777963070 |
| Omitted/null/empty collection patch semantics | `tests/catalog/test_catalog_schemas.py` | Pydantic contract/unit | Main CI 48777963070 |
| Invalid record DTO and malformed whole-snapshot distinction | `tests/catalog/test_catalog_schemas.py` | Pydantic contract/unit | Main CI 48777963070 |
| API-key hashing, ownership and revoked-key rejection | `tests/test_api_key_security.py` | Service/unit | Main CI 48777963070 |
| Concurrent event idempotency and payload conflict | `tests/test_webhook_integration.py` | PostgreSQL integration | Main CI 48777963070 |
| Immutable webhook payload bytes and retry byte preservation | `tests/test_webhook_payload_body.py` | PostgreSQL + controlled HTTP | Main CI 48777963070 |
| Retryable versus permanent receiver outcomes | `tests/test_webhook_payload_body.py::test_worker_records_retryable_and_permanent_receiver_outcomes` | PostgreSQL + controlled HTTP | Main CI 48777963070 |
| Outbox enqueue marker and duplicate-publish prevention | `tests/test_outbox_integration.py` | PostgreSQL + fake queue | Main CI 48777963070 |
| Outbox enqueue failure leaves delivery recoverable | `tests/test_outbox_integration.py` | PostgreSQL + fake queue | Main CI 48777963070 |
| Lease ownership, takeover and stale-worker fencing | `tests/test_delivery_leases.py` | PostgreSQL concurrency integration | Main CI 48777963070 |
| Liveness/readiness and metrics token boundary | `tests/test_health.py`, `tests/test_metrics_auth.py` | FastAPI test client | Main CI 48777963070 |
| Prometheus text-format parsing for database-derived webhook series | Missing regression test | Metrics integration | Known issue: double-escaped newline in `app/routes/v1/metrics.py:38,47,50`; Account 3 fix/test pending |
| Structured log credential redaction | `tests/test_logging_redaction.py` | Unit/security | Main CI 48777963070 |
| Python/Java crypto contract | `tests/test_webhook_contracts.py`, Java `CryptoContractTest.java` | Unit/contract | Main CI 48777963070 |

## Account 2 adapter coverage (PR #10 only)

| Requirement / behaviour | Test path | Test type | Evidence |
|---|---|---|---|
| Alpha flat `alpha-v1` and Beta nested `beta-v2` normalize to equivalent catalog data | `tests/partners/test_adapters.py` | Unit/contract | PR #10 branch CI 48778868363 |
| Adapter record errors, duplicate inputs and unsupported schema versions | `tests/partners/test_adapters.py` | Unit/contract | PR #10 branch CI 48778868363 |
| Deterministic local Alpha/Beta simulator and failure scenarios | `tests/partners/test_simulator_api.py` | FastAPI test client | PR #10 branch CI 48778868363 |
| Partner HTTP timeout, status classification, Retry-After, malformed JSON, response size and redaction | `tests/partners/test_http_client.py` | Deterministic HTTPX MockTransport | PR #10 branch CI 48778868363 |

These rows are passing on the Account 2 branch head, not on current main.

## Account 4 regression coverage (draft PR #9)

| Requirement / behaviour | Test path | Test type | Evidence |
|---|---|---|---|
| Unauthenticated integration requests are rejected; integration ownership enforced | `tests/test_api_regressions.py::test_api_key_http_lifecycle_and_tenant_boundaries` | FastAPI + PostgreSQL | PR #9 CI 48777845914 |
| API-key create/list/rotate/revoke and secret non-disclosure | Same test | FastAPI + PostgreSQL | PR #9 CI 48777845914 |
| Webhook create/list/deactivate and signing-secret non-disclosure | `tests/test_api_regressions.py::test_webhook_http_lifecycle_history_idempotency_and_manual_retry` | FastAPI + PostgreSQL | PR #9 CI 48777845914 |
| Event idempotency, delivery history and manual retry | Same test | FastAPI + PostgreSQL | PR #9 CI 48777845914 |
| Cross-tenant delivery history and retry are rejected | Same test | FastAPI + PostgreSQL | PR #9 CI 48777845914 |
| Bounded webhook retry budget ends in EXHAUSTED without attempt three | `tests/test_webhook_exhaustion.py::test_retry_budget_exhaustion_stops_after_configured_attempts` | PostgreSQL + controlled receiver transport | PR #9 CI 48777845914 |

These tests have passed on the pre-refresh Account 4 branch. The new PR CI
after rebasing onto current main must be recorded before the changes are
declared green against the combined tree.

## Catalog end-to-end and operational acceptance still blocked

| Requirement | Required test location | Test type | Evidence / blocker |
|---|---|---|---|
| Persist complete Alpha catalog: merchant, store, category, products, variants and modifiers | `tests/catalog/integration/` | FastAPI + PostgreSQL | Blocked: partner adapter and ingestion workflow not merged together |
| Persist complete Beta catalog | `tests/catalog/integration/` | FastAPI + PostgreSQL | Blocked: partner adapter and ingestion workflow not merged together |
| Repeated snapshot and idempotency-key replay | `tests/catalog/integration/` | PostgreSQL | Blocked: ingestion service absent on main |
| Newer snapshot updates product state | `tests/catalog/integration/` | PostgreSQL | Blocked: ingestion service absent on main |
| Partial field update preserves omitted values; explicit null/empty clears | `tests/catalog/integration/` | PostgreSQL | DTO contract exists; persistence application logic absent |
| Invalid product quarantine while valid records continue | `tests/catalog/integration/` | PostgreSQL | DTO/schema supports error record; workflow absent |
| Older source snapshot cannot overwrite newer product | `tests/catalog/integration/` | PostgreSQL | Timestamp field exists; stale-write comparison absent |
| 429/503/timeout bounded retries and 401 no blind retry | `tests/catalog/integration/` | Controlled partner transport | Account 2 classifies errors; Account 3 retry orchestration absent |
| Malformed JSON and unsupported schema terminal behaviour | `tests/catalog/integration/` | Controlled partner transport | Adapter contract on PR #10; workflow integration pending |
| Retry exhaustion and manual catalog replay | `tests/catalog/integration/` | PostgreSQL + controlled transport | Replay link column exists; replay operation absent |
| Database transaction failure not reported as success | `tests/catalog/integration/` | PostgreSQL fault injection | Workflow transaction boundary not implemented |
| Redis interruption and worker restart preserve catalog-linked outbox intent | `tests/catalog/integration/` | PostgreSQL + Redis | Existing generic outbox verified; catalog event integration absent |
| Catalog metrics agree with persisted runs and product outcomes | `tests/catalog/operations/` | Prometheus + PostgreSQL | Account 3 catalog metrics absent |

## Evidence categories

- **Unit/contract:** deterministic validation and mapping behaviour without
  external services.
- **PostgreSQL integration:** real SQLAlchemy persistence against CI
  PostgreSQL after Alembic migrations.
- **Redis integration:** existing generic outbox/queue tests against CI Redis
  where required.
- **Controlled HTTP:** HTTPX MockTransport or test monkeypatches; no tests
  depend on public partner internet services.
- **Manual operational demonstration:** must be separately recorded with
  commit, environment, operator actions and observed result. No production
  ingestion or recovery demonstration is claimed.
