# Catalog ingestion and platform test matrix

## Evidence policy

Current `main` commit:
`5809138b84a2ae964751f12486328513cbecf6ae`.

Main CI:
[Run 48777963070](https://github.com/sharanyasharma8/integration-hub/actions/runs/48777963070)
passed with **89 Python tests**, **76% line coverage**, and **20 Java tests**.

Account 4's latest PR #9 head is
`7485797a47e7b46cdb9c8a3a1a2133c734b6c5b8`.
[CI run 48789752951](https://github.com/sharanyasharma8/integration-hub/actions/runs/48789752951)
passed with **92 Python tests**, **13 skipped**, **83% coverage**, and
**20 Java tests**. The 13 skips are the new catalog acceptance tests because
PR #9 is still based on main, where the catalog routes/partner modules do not
exist. They did not execute and are not acceptance passes.

Account 1 PR #11 CI 48782206991 passed 93 Python / 76% coverage / 20 Java.
Account 2 PR #10 source CI 48782496379 passed 153 Python (one skipped) /
79% coverage / 20 Java.
Account 3 PR #12 latest CI [48790136702](https://github.com/sharanyasharma8/integration-hub/actions/runs/48790136702) is green on head
`e27704d5294cc2ec773ca7972b94ffa0589844eb`: **135 Python passed, 4 skipped, 80% coverage, 20 Java passed**.
The earlier transaction-counter and omitted-child-availability failures have
been corrected. PR #12 remains draft and targets main rather than PR #10;
rebase/retarget it so the real Alpha/Beta adapters are in its ancestry.
The Account 4 no-run health regression has not yet executed against the
combined route stack.

Do not aggregate these branch numbers as a single main result. A test is not
marked integrated merely because an adjacent PR passes CI.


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
| Prometheus text-format parsing for database-derived webhook and catalog series | `tests/catalog/operations/test_catalog_metrics_acceptance.py::test_metrics_endpoint_parses_and_reconciles_database_derived_catalog_and_webhook_series` | FastAPI + PostgreSQL + Prometheus parser | Authored in PR #9; skipped in current CI until upstream PR stack is merged; PR #12 corrects newline formatting |
| Structured log credential redaction | `tests/test_logging_redaction.py` | Unit/security | Main CI 48777963070 |
| Python/Java crypto contract | `tests/test_webhook_contracts.py`, Java `CryptoContractTest.java` | Unit/contract | Main CI 48777963070 |

## Account 2 adapter coverage (PR #10 only)

| Requirement / behaviour | Test path | Test type | Evidence |
|---|---|---|---|
| Alpha flat `alpha-v1` and Beta nested `beta-v2` normalize to equivalent catalog data | `tests/partners/test_adapters.py` | Unit/contract | PR #10 branch CI 48782496379 |
| Adapter record errors, duplicate inputs and unsupported schema versions | `tests/partners/test_adapters.py` | Unit/contract | PR #10 branch CI 48782496379 |
| Deterministic local Alpha/Beta simulator and failure scenarios | `tests/partners/test_simulator_api.py` | FastAPI test client | PR #10 branch CI 48782496379 |
| Partner HTTP timeout, status classification, Retry-After, malformed JSON, response size and redaction | `tests/partners/test_http_client.py` | Deterministic HTTPX MockTransport | PR #10 branch CI 48782496379 |

| Partner merchant/store IDs are retained in the canonical snapshot | `tests/partners/test_adapters.py::test_external_partner_merchant_and_store_ids_are_retained_in_snapshot_data` | Adapter contract | PR #10 CI 48782171718 |
| Identical duplicates produce one accepted record and no-op duplicate records | `tests/partners/test_adapters.py::test_identical_duplicate_records_have_one_accepted_record_and_noop_copies` | Adapter contract | PR #10 CI 48782171718 |
| Conflicting duplicate IDs quarantine every row in that group | `tests/partners/test_adapters.py::test_conflicting_duplicate_identifiers_quarantine_every_record_in_group` | Adapter contract | PR #10 CI 48782171718 |
| Omitted fields remain omitted; explicit null and empty collections preserve patch semantics | `tests/partners/test_adapters.py` | Adapter contract | PR #10 CI 48782171718 |

These rows passed on the current Account 2 draft branch head, not on current main.

## Account 1 integrity correction coverage (open PR #11)

The current `main` branch still reflects migration 0006. PR #11 adds
`0007_catalog_integrity`, required external identity fields on
`CanonicalCatalogSnapshot`, composite ownership constraints and nullable
availability semantics.

| Requirement | Test path | Test type | Evidence |
|---|---|---|---|
| Snapshot merchant/store identifiers are required and non-empty | `tests/catalog/test_catalog_schemas.py` | Pydantic contract | PR #11 CI 48782206991 |
| Product must reference a store configured for the same Integration | `tests/catalog/test_catalog_models.py` | PostgreSQL | PR #11 CI 48782206991 |
| Product category must belong to same Integration; category deletion clears only category_id | `tests/catalog/test_catalog_models.py` | PostgreSQL | PR #11 CI 48782206991 |
| Nullable variant/modifier-option availability preserves unknown vs true/false | `tests/catalog/test_catalog_models.py` | PostgreSQL | PR #11 CI 48782206991 |
| Migration lineage 0006 to 0007 on empty and existing schema | `tests/catalog/test_catalog_migration.py` | Alembic/PostgreSQL | PR #11 CI 48782206991 |

## Account 4 regression coverage (draft PR #9)

| Requirement / behaviour | Test path | Test type | Evidence |
|---|---|---|---|
| Unauthenticated integration requests are rejected; integration ownership enforced | `tests/test_api_regressions.py::test_api_key_http_lifecycle_and_tenant_boundaries` | FastAPI + PostgreSQL | PR #9 CI 48782116096 |
| API-key create/list/rotate/revoke and secret non-disclosure | Same test | FastAPI + PostgreSQL | PR #9 CI 48782116096 |
| Webhook create/list/deactivate and signing-secret non-disclosure | `tests/test_api_regressions.py::test_webhook_http_lifecycle_history_idempotency_and_manual_retry` | FastAPI + PostgreSQL | PR #9 CI 48782116096 |
| Event idempotency, delivery history and manual retry | Same test | FastAPI + PostgreSQL | PR #9 CI 48782116096 |
| Cross-tenant delivery history and retry are rejected | Same test | FastAPI + PostgreSQL | PR #9 CI 48782116096 |
| Bounded webhook retry budget ends in EXHAUSTED without attempt three | `tests/test_webhook_exhaustion.py::test_retry_budget_exhaustion_stops_after_configured_attempts` | PostgreSQL + controlled receiver transport | PR #9 CI 48782116096 |

These tests have passed on the rebased Account 4 branch. The final PR-head CI evidence is recorded above.

## Account 4 catalog acceptance implementation (PR #9)

| Requirement / behaviour | Test path | Type | Current evidence |
|---|---|---|---|
| Alpha flat `alpha-v1` full catalog persisted via real adapter/service/API | `tests/catalog/integration/test_partner_catalog_acceptance.py::test_partner_alpha_and_beta_api_sync_persist_full_catalog_and_reuse_idempotency_key` | FastAPI + PostgreSQL + controlled HTTP | Authored; skipped on PR #9 main-based CI |
| Beta nested `beta-v2` full catalog persisted via real adapter/service/API | Same parameterized Alpha/Beta test | FastAPI + PostgreSQL + controlled HTTP | Authored; skipped |
| Equivalent Alpha/Beta envelopes yield equivalent canonical products and child entities | `test_equivalent_alpha_and_beta_envelopes_create_equivalent_canonical_entities` | FastAPI + PostgreSQL + controlled HTTP | Authored; skipped |
| Idempotency-key repeat reuses run and creates no duplicate products | Full catalog sync test | FastAPI + PostgreSQL | Authored; skipped |
| Newer partial update preserves omitted attributes/children | `test_partial_updates_explicit_null_empty_collections_malformed_records_and_stale_snapshot` | PostgreSQL | Authored; skipped |
| Explicit null clears nullable description; explicit empty lists clear variants/modifiers | Same data-quality test | PostgreSQL | Authored; skipped |
| Malformed product quarantined while valid product is ingested | Same data-quality test | PostgreSQL | Authored; skipped |
| Older snapshot is recorded stale and cannot regress product state | Same data-quality test | PostgreSQL | Authored; skipped |
| Timeout, 429, 503 retry; 401 is terminal | `test_partner_timeout_429_503_and_authentication_failure_classification` | HTTPX MockTransport + PostgreSQL | Authored; four parameter cases skipped |
| Retry exhaustion, replay after partner recovery, replay idempotency and no duplicates | `test_retry_exhaustion_then_replay_recovers_once_without_duplicate_products` | FastAPI + PostgreSQL + controlled HTTP | Authored; skipped |
| Unexpected merchant/store identity rejected before catalog writes | `test_unexpected_partner_merchant_or_store_identity_is_rejected_before_any_catalog_write` | FastAPI + PostgreSQL | Authored; two parameter cases skipped |
| Product and completion outbox roll back together on commit failure | `test_catalog_products_and_completion_outbox_roll_back_together_on_commit_failure` | PostgreSQL fault injection | Authored; skipped |
| Empty-history health returns null last-run status | `test_health_endpoint_returns_null_last_run_when_catalog_has_not_synced` | FastAPI + PostgreSQL | Authored regression; not yet executed against PR #12 in PR #9's test base |
| Prometheus output parses and DB-derived metrics reconcile with PostgreSQL | `tests/catalog/operations/test_catalog_metrics_acceptance.py::test_metrics_endpoint_parses_and_reconciles_database_derived_catalog_and_webhook_series` | FastAPI + PostgreSQL + Prometheus text parser | Authored; skipped |

The acceptance support module uses the real FastAPI app, Account 3's
`CatalogIngestionService`, the default Alpha/Beta adapter registry and the
real `PartnerHttpClient`. Only the HTTP transport is replaced by an
`httpx.MockTransport` reply queue. The tests use PostgreSQL models and the
Alembic-provisioned CI schema; no fake application service or public partner
network is used.

The 13 parameter-expanded acceptance tests above are skipped on current PR #9
because the branch is based on main, where PR #10's partner client and PR #12's
catalog routes/service are not available. They must execute only after the
ordered upstream stack is merged/rebased. The health regression must then
verify HTTP 200 and a null last-run status for an empty run list.


## Evidence categories

- **Unit/contract:** deterministic DTO, adapter and data-quality behaviour.
- **PostgreSQL integration:** real SQLAlchemy persistence against CI PostgreSQL
  after Alembic migrations. The new PR #9 catalog acceptance cases have not yet
  executed.
- **Redis integration:** existing generic outbox and rate-limit tests use CI
  Redis; the catalog partner fetch itself is synchronous and does not use
  Redis as a job queue.
- **Controlled partner HTTP:** the new catalog tests use HTTPX MockTransport
  with deterministic timeout/status/JSON fixtures. No public partner endpoint
  is contacted.
- **CI:** cite the exact commit/run. PR #9's latest CI passed 92 tests and
  skipped 13 catalog cases. PR #12's latest CI passed 135 Python tests, skipped
  4, reported 80% coverage and passed 20 Java tests.
- **Manual operational demonstration:** not performed. No production
  ingestion, live partner run or recovery drill is claimed.

