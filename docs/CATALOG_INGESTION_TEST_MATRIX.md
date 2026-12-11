# Catalog ingestion and platform test matrix

## Evidence policy

Latest observed main commit:
39868350158d1eb650e63e03ac2c0725edf20276.

PR #13 and PR #12 are merged into main. Their exact-head candidate CI
evidence is:
- PR #13: [run 48825207876](https://github.com/sharanyasharma8/integration-hub/actions/runs/48825207876),
  both Python/PostgreSQL/Ruff/Docker and Java jobs passed.
- PR #12: [run 48825886331](https://github.com/sharanyasharma8/integration-hub/actions/runs/48825886331),
  254 Python tests, 82% coverage, Ruff/PostgreSQL/Docker passed, and
  20 Java tests plus runtime image build passed.

PR #9 is the expanded acceptance, operational-regression and documentation
layer. Its earlier integrated code/test head passed
[run 48802872716](https://github.com/sharanyasharma8/integration-hub/actions/runs/48802872716):
299 Python tests, 86% repository coverage, zero skips, and 20 Java tests.
The current retargeted PR #9 head was created after that run; those historical
results are not evidence for the exact final candidate. Fresh CI on the
current PR #9 head is required before merge.

Do not aggregate different commits' coverage percentages into a single
mainline coverage claim. A green PR candidate is not evidence of a live
partner connection, production deployment or manual recovery drill.

The abandoned-processing-run recovery mechanism is not implemented or tested
yet. Existing catalog acceptance tests cover retry/replay for terminal runs,
not crash recovery for a run left in processing.

## Tests present and passing on current main

| Requirement / behaviour | Test path | Test type | Evidence |
|---|---|---|---|
| Catalog merchant/store/product relationship, JSONB and timestamps | `tests/catalog/test_catalog_models.py::test_catalog_entities_relationships_decimal_jsonb_and_timestamps` | PostgreSQL integration | Main CI 48794032806 |
| External IDs unique within merchant/store/integration scopes | `tests/catalog/test_catalog_models.py::test_external_identifiers_are_unique_only_within_their_parent_scope` | PostgreSQL integration | Main CI 48794032806 |
| Variant, modifier and catalog-connection uniqueness | `tests/catalog/test_catalog_models.py::test_variant_modifier_and_catalog_connection_uniqueness_constraints` | PostgreSQL integration | Main CI 48794032806 |
| Child cascade and model/schema metadata alignment | `tests/catalog/test_catalog_models.py::test_product_children_cascade_and_database_metadata_matches_models` | PostgreSQL integration | Main CI 48794032806 |
| Omitted/null/empty collection patch semantics | `tests/catalog/test_catalog_schemas.py` | Pydantic contract/unit | Main CI 48794032806 |
| Invalid record DTO and malformed whole-snapshot distinction | `tests/catalog/test_catalog_schemas.py` | Pydantic contract/unit | Main CI 48794032806 |
| API-key hashing, ownership and revoked-key rejection | `tests/test_api_key_security.py` | Service/unit | Main CI 48794032806 |
| Concurrent event idempotency and payload conflict | `tests/test_webhook_integration.py` | PostgreSQL integration | Main CI 48794032806 |
| Immutable webhook payload bytes and retry byte preservation | `tests/test_webhook_payload_body.py` | PostgreSQL + controlled HTTP | Main CI 48794032806 |
| Retryable versus permanent receiver outcomes | `tests/test_webhook_payload_body.py::test_worker_records_retryable_and_permanent_receiver_outcomes` | PostgreSQL + controlled HTTP | Main CI 48794032806 |
| Outbox enqueue marker and duplicate-publish prevention | `tests/test_outbox_integration.py` | PostgreSQL + fake queue | Main CI 48794032806 |
| Outbox enqueue failure leaves delivery recoverable | `tests/test_outbox_integration.py` | PostgreSQL + fake queue | Main CI 48794032806 |
| Lease ownership, takeover and stale-worker fencing | `tests/test_delivery_leases.py` | PostgreSQL concurrency integration | Main CI 48794032806 |
| Liveness/readiness and metrics token boundary | `tests/test_health.py`, `tests/test_metrics_auth.py` | FastAPI test client | Main CI 48794032806 |
| Prometheus text-format parsing for database-derived webhook and catalog series | `tests/catalog/operations/test_catalog_metrics_acceptance.py::test_metrics_endpoint_parses_and_reconciles_database_derived_catalog_and_webhook_series` | FastAPI + PostgreSQL + Prometheus parser | Passed in integrated PR #9 CI 48802872716; PR #12 corrects newline formatting |
| Structured log credential redaction | `tests/test_logging_redaction.py` | Unit/security | Main CI 48794032806 |
| Python/Java crypto contract | `tests/test_webhook_contracts.py`, Java `CryptoContractTest.java` | Unit/contract | Main CI 48794032806 |

## Account 2 adapter coverage (merged into main)

| Requirement / behaviour | Test path | Test type | Evidence |
|---|---|---|---|
| Alpha flat `alpha-v1` and Beta nested `beta-v2` normalize to equivalent catalog data | `tests/partners/test_adapters.py` | Unit/contract | Main CI 48794032806 |
| Adapter record errors, duplicate inputs and unsupported schema versions | `tests/partners/test_adapters.py` | Unit/contract | Main CI 48794032806 |
| Deterministic local Alpha/Beta simulator and failure scenarios | `tests/partners/test_simulator_api.py` | FastAPI test client | Main CI 48794032806 |
| Partner HTTP timeout, status classification, Retry-After, malformed JSON, response size and redaction | `tests/partners/test_http_client.py` | Deterministic HTTPX MockTransport | Main CI 48794032806 |

| Partner merchant/store IDs are retained in the canonical snapshot | `tests/partners/test_adapters.py::test_external_partner_merchant_and_store_ids_are_retained_in_snapshot_data` | Adapter contract | PR #10 CI 48782171718 |
| Identical duplicates produce one accepted record and no-op duplicate records | `tests/partners/test_adapters.py::test_identical_duplicate_records_have_one_accepted_record_and_noop_copies` | Adapter contract | PR #10 CI 48782171718 |
| Conflicting duplicate IDs quarantine every row in that group | `tests/partners/test_adapters.py::test_conflicting_duplicate_identifiers_quarantine_every_record_in_group` | Adapter contract | PR #10 CI 48782171718 |
| Omitted fields remain omitted; explicit null and empty collections preserve patch semantics | `tests/partners/test_adapters.py` | Adapter contract | PR #10 CI 48782171718 |

These rows were validated on the PR #10 candidate before merge and are now part of main; no separate post-merge main CI run is asserted here.

## Account 1 integrity correction coverage (merged into main)

PR #11 is merged into `main`. Current main includes migration
`0007_catalog_integrity`, required external identity fields on
`CanonicalCatalogSnapshot`, composite ownership constraints and nullable
availability semantics. The main CI evidence above includes the migration
lineage and PostgreSQL model/schema tests.

| Requirement | Test path | Test type | Evidence |
|---|---|---|---|
| Snapshot merchant/store identifiers are required and non-empty | `tests/catalog/test_catalog_schemas.py` | Pydantic contract | Main CI 48794032806 |
| Product must reference a store configured for the same Integration | `tests/catalog/test_catalog_models.py` | PostgreSQL | Main CI 48794032806 |
| Product category must belong to same Integration; category deletion clears only category_id | `tests/catalog/test_catalog_models.py` | PostgreSQL | Main CI 48794032806 |
| Nullable variant/modifier-option availability preserves unknown vs true/false | `tests/catalog/test_catalog_models.py` | PostgreSQL | Main CI 48794032806 |
| Migration lineage 0006 to 0007 on empty and existing schema | `tests/catalog/test_catalog_migration.py` | Alembic/PostgreSQL | Main CI 48794032806 |

## Account 4 regression coverage (integrated PR #9 branch)

| Requirement / behaviour | Test path | Test type | Evidence |
|---|---|---|---|
| Unauthenticated integration requests are rejected; integration ownership enforced | `tests/test_api_regressions.py::test_api_key_http_lifecycle_and_tenant_boundaries` | FastAPI + PostgreSQL | PR #9 CI 48782116096 |
| API-key create/list/rotate/revoke and secret non-disclosure | Same test | FastAPI + PostgreSQL | PR #9 CI 48782116096 |
| Webhook create/list/deactivate and signing-secret non-disclosure | `tests/test_api_regressions.py::test_webhook_http_lifecycle_history_idempotency_and_manual_retry` | FastAPI + PostgreSQL | PR #9 CI 48782116096 |
| Event idempotency, delivery history and manual retry | Same test | FastAPI + PostgreSQL | PR #9 CI 48782116096 |
| Cross-tenant delivery history and retry are rejected | Same test | FastAPI + PostgreSQL | PR #9 CI 48782116096 |
| Bounded webhook retry budget ends in EXHAUSTED without attempt three | `tests/test_webhook_exhaustion.py::test_retry_budget_exhaustion_stops_after_configured_attempts` | PostgreSQL + controlled receiver transport | PR #9 CI 48782116096 |

These regression tests also passed in the integrated PR #9 CI run
48802872716.

## Account 4 catalog acceptance implementation (integrated PR #9 branch)

| Requirement / behaviour | Test path | Type | Current evidence |
|---|---|---|---|
| Alpha flat `alpha-v1` full catalog persisted via real adapter/service/API | `tests/catalog/integration/test_partner_catalog_acceptance.py::test_partner_alpha_and_beta_api_sync_persist_full_catalog_and_reuse_idempotency_key` | FastAPI + PostgreSQL + controlled HTTP | Passed in integrated PR #9 CI 48802872716 |
| Beta nested `beta-v2` full catalog persisted via real adapter/service/API | Same parameterized Alpha/Beta test | FastAPI + PostgreSQL + controlled HTTP | Passed in integrated PR #9 CI 48802872716 |
| Equivalent Alpha/Beta envelopes yield equivalent canonical products and child entities | `test_equivalent_alpha_and_beta_envelopes_create_equivalent_canonical_entities` | FastAPI + PostgreSQL + controlled HTTP | Passed in integrated PR #9 CI 48802872716 |
| Idempotency-key repeat reuses run and creates no duplicate products | Full catalog sync test | FastAPI + PostgreSQL | Passed in integrated PR #9 CI 48802872716 |
| Newer partial update preserves omitted attributes/children | `test_partial_updates_explicit_null_empty_collections_malformed_records_and_stale_snapshot` | PostgreSQL | Passed in integrated PR #9 CI 48802872716 |
| Explicit null clears nullable description; explicit empty lists clear variants/modifiers | Same data-quality test | PostgreSQL | Passed in integrated PR #9 CI 48802872716 |
| Malformed product quarantined while valid product is ingested | Same data-quality test | PostgreSQL | Passed in integrated PR #9 CI 48802872716 |
| Older snapshot is recorded stale and cannot regress product state | Same data-quality test | PostgreSQL | Passed in integrated PR #9 CI 48802872716 |
| Timeout, 429, 503 retry; 401 is terminal | `test_partner_timeout_429_503_and_authentication_failure_classification` | HTTPX MockTransport + PostgreSQL | Passed in integrated PR #9 CI 48802872716 |
| Retry exhaustion, replay after partner recovery, replay idempotency and no duplicates | `test_retry_exhaustion_then_replay_recovers_once_without_duplicate_products` | FastAPI + PostgreSQL + controlled HTTP | Passed in integrated PR #9 CI 48802872716 |
| Unexpected merchant/store identity rejected before catalog writes | `test_unexpected_partner_merchant_or_store_identity_is_rejected_before_any_catalog_write` | FastAPI + PostgreSQL | Passed in integrated PR #9 CI 48802872716 |
| Product and completion outbox roll back together on commit failure | `test_catalog_products_and_completion_outbox_roll_back_together_on_commit_failure` | PostgreSQL fault injection | Passed in integrated PR #9 CI 48802872716 |
| Empty-history health returns null last-run status | `test_health_endpoint_returns_null_last_run_when_catalog_has_not_synced` | FastAPI + PostgreSQL | Passed in integrated PR #9 CI 48802872716 |
| Prometheus output parses and DB-derived metrics reconcile with PostgreSQL | `tests/catalog/operations/test_catalog_metrics_acceptance.py::test_metrics_endpoint_parses_and_reconciles_database_derived_catalog_and_webhook_series` | FastAPI + PostgreSQL + Prometheus text parser | Passed in integrated PR #9 CI 48802872716 |

The acceptance support module uses the real FastAPI app, Account 3's
`CatalogIngestionService`, the default Alpha/Beta adapter registry and the
real `PartnerHttpClient`. Only the HTTP transport is replaced by an
`httpx.MockTransport` reply queue. The tests use PostgreSQL models and the
Alembic-provisioned CI schema; no fake application service or public partner
network is used.

The acceptance scenarios above ran on a branch whose history and tree include
the merged partner implementation and integrated ingestion service. Required
modules no longer use `pytest.importorskip` guards. The integrated PR #9 CI
run 48802872716 passed 299 tests with no skips. The health regression returned
HTTP 200 and a null last-run status for an empty run list.


## Evidence categories

- **Unit/contract:** deterministic DTO, adapter and data-quality behaviour.
- **PostgreSQL integration:** real SQLAlchemy persistence against CI PostgreSQL
  after Alembic migrations. The PR #9 integrated acceptance suite passed in
  CI run 48802872716.
- **Redis integration:** existing generic outbox and rate-limit tests use CI
  Redis; the catalog partner fetch itself is synchronous and does not use
  Redis as a job queue.
- **Controlled partner HTTP:** the new catalog tests use HTTPX MockTransport
  with deterministic timeout/status/JSON fixtures. No public partner endpoint
  is contacted.
- **CI:** cite the exact commit/run. Main's pre-catalog baseline CI 48794032806
  passed 171 Python tests, 79% coverage and 20 Java tests. PR #13 exact-head
  CI 48825207876 passed; PR #12 exact retargeted candidate CI 48825886331
  passed 254 Python tests, 82% coverage and 20 Java tests. Historical
  integrated PR #9 CI 48802872716 passed 299 Python tests, 86% coverage,
  zero skips and 20 Java tests on code/test head 66d9880; it does not validate
  the current retargeted PR #9 head.
- **Manual operational demonstration:** not performed. No production
  ingestion, live partner run or recovery drill is claimed.

