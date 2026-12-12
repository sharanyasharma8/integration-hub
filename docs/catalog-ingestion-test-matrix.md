# Catalog ingestion and platform test matrix

## Evidence

The current main CI workflow passes 315 Python tests at 86% repository coverage, Ruff, PostgreSQL migration and backfill checks, the production Docker build, and 20 Java tests with no failures or skips. The matrix below lists automated coverage. A passing test suite does not establish live partner connectivity, production deployment, or a completed recovery drill.

## Tests present and passing on current main

| Requirement / behaviour | Test path | Test type | Evidence |
|---|---|---|---|
| Catalog merchant/store/product relationship, JSONB and timestamps | `tests/catalog/test_catalog_models.py::test_catalog_entities_relationships_decimal_jsonb_and_timestamps` | PostgreSQL integration | Main CI main CI |
| External IDs unique within merchant/store/integration scopes | `tests/catalog/test_catalog_models.py::test_external_identifiers_are_unique_only_within_their_parent_scope` | PostgreSQL integration | Main CI main CI |
| Variant, modifier and catalog-connection uniqueness | `tests/catalog/test_catalog_models.py::test_variant_modifier_and_catalog_connection_uniqueness_constraints` | PostgreSQL integration | Main CI main CI |
| Child cascade and model/schema metadata alignment | `tests/catalog/test_catalog_models.py::test_product_children_cascade_and_database_metadata_matches_models` | PostgreSQL integration | Main CI main CI |
| Omitted/null/empty collection patch semantics | `tests/catalog/test_catalog_schemas.py` | Pydantic contract/unit | Main CI main CI |
| Invalid record DTO and malformed whole-snapshot distinction | `tests/catalog/test_catalog_schemas.py` | Pydantic contract/unit | Main CI main CI |
| API-key hashing, ownership and revoked-key rejection | `tests/test_api_key_security.py` | Service/unit | Main CI main CI |
| Concurrent event idempotency and payload conflict | `tests/test_webhook_integration.py` | PostgreSQL integration | Main CI main CI |
| Immutable webhook payload bytes and retry byte preservation | `tests/test_webhook_payload_body.py` | PostgreSQL + controlled HTTP | Main CI main CI |
| Retryable versus permanent receiver outcomes | `tests/test_webhook_payload_body.py::test_worker_records_retryable_and_permanent_receiver_outcomes` | PostgreSQL + controlled HTTP | Main CI main CI |
| Outbox enqueue marker and duplicate-publish prevention | `tests/test_outbox_integration.py` | PostgreSQL + fake queue | Main CI main CI |
| Outbox enqueue failure leaves delivery recoverable | `tests/test_outbox_integration.py` | PostgreSQL + fake queue | Main CI main CI |
| Lease ownership, takeover and stale-worker fencing | `tests/test_delivery_leases.py` | PostgreSQL concurrency integration | Main CI main CI |
| Liveness/readiness and metrics token boundary | `tests/test_health.py`, `tests/test_metrics_auth.py` | FastAPI test client | Main CI main CI |
| Prometheus text-format parsing for database-derived webhook and catalog series | `tests/catalog/operations/test_catalog_metrics_acceptance.py::test_metrics_endpoint_parses_and_reconciles_database_derived_catalog_and_webhook_series` | FastAPI + PostgreSQL + Prometheus parser | Passed in main CI main CI; main corrects newline formatting |
| Structured log credential redaction | `tests/test_logging_redaction.py` | Unit/security | Main CI main CI |
| Python/Java crypto contract | `tests/test_webhook_contracts.py`, Java `CryptoContractTest.java` | Unit/contract | Main CI main CI |

## Partner adapter tests

| Requirement / behaviour | Test path | Test type | Evidence |
|---|---|---|---|
| Alpha flat `alpha-v1` and Beta nested `beta-v2` normalize to equivalent catalog data | `tests/partners/test_adapters.py` | Unit/contract | Main CI main CI |
| Adapter record errors, duplicate inputs and unsupported schema versions | `tests/partners/test_adapters.py` | Unit/contract | Main CI main CI |
| Deterministic local Alpha/Beta simulator and failure scenarios | `tests/partners/test_simulator_api.py` | FastAPI test client | Main CI main CI |
| Partner HTTP timeout, status classification, Retry-After, malformed JSON, response size and redaction | `tests/partners/test_http_client.py` | Deterministic HTTPX MockTransport | Main CI main CI |

| Partner merchant/store IDs are retained in the canonical snapshot | `tests/partners/test_adapters.py::test_external_partner_merchant_and_store_ids_are_retained_in_snapshot_data` | Adapter contract | main CI main CI |
| Identical duplicates produce one accepted record and no-op duplicate records | `tests/partners/test_adapters.py::test_identical_duplicate_records_have_one_accepted_record_and_noop_copies` | Adapter contract | main CI main CI |
| Conflicting duplicate IDs quarantine every row in that group | `tests/partners/test_adapters.py::test_conflicting_duplicate_identifiers_quarantine_every_record_in_group` | Adapter contract | main CI main CI |
| Omitted fields remain omitted; explicit null and empty collections preserve patch semantics | `tests/partners/test_adapters.py` | Adapter contract | main CI main CI |

These adapter regressions are part of main and run in CI.

## Catalog integrity tests

Main includes migration
`0007_catalog_integrity`, required external identity fields on
`CanonicalCatalogSnapshot`, composite ownership constraints and nullable
availability semantics. The main CI evidence above includes the migration
lineage and PostgreSQL model/schema tests.

| Requirement | Test path | Test type | Evidence |
|---|---|---|---|
| Snapshot merchant/store identifiers are required and non-empty | `tests/catalog/test_catalog_schemas.py` | Pydantic contract | Main CI main CI |
| Product must reference a store configured for the same Integration | `tests/catalog/test_catalog_models.py` | PostgreSQL | Main CI main CI |
| Product category must belong to same Integration; category deletion clears only category_id | `tests/catalog/test_catalog_models.py` | PostgreSQL | Main CI main CI |
| Nullable variant/modifier-option availability preserves unknown vs true/false | `tests/catalog/test_catalog_models.py` | PostgreSQL | Main CI main CI |
| Migration lineage 0006 to 0007 on empty and existing schema | `tests/catalog/test_catalog_migration.py` | Alembic/PostgreSQL | Main CI main CI |

## API and webhook regression tests

| Requirement / behaviour | Test path | Test type | Evidence |
|---|---|---|---|
| Unauthenticated integration requests are rejected; integration ownership enforced | `tests/test_api_regressions.py::test_api_key_http_lifecycle_and_tenant_boundaries` | FastAPI + PostgreSQL | main CI main CI |
| API-key create/list/rotate/revoke and secret non-disclosure | Same test | FastAPI + PostgreSQL | main CI main CI |
| Webhook create/list/deactivate and signing-secret non-disclosure | `tests/test_api_regressions.py::test_webhook_http_lifecycle_history_idempotency_and_manual_retry` | FastAPI + PostgreSQL | main CI main CI |
| Event idempotency, delivery history and manual retry | Same test | FastAPI + PostgreSQL | main CI main CI |
| Cross-tenant delivery history and retry are rejected | Same test | FastAPI + PostgreSQL | main CI main CI |
| Bounded webhook retry budget ends in EXHAUSTED without attempt three | `tests/test_webhook_exhaustion.py::test_retry_budget_exhaustion_stops_after_configured_attempts` | PostgreSQL + controlled receiver transport | main CI main CI |

These regression tests run in main CI.

## End-to-end catalog tests

| Requirement / behaviour | Test path | Type | Current evidence |
|---|---|---|---|
| Alpha flat `alpha-v1` full catalog persisted via real adapter/service/API | `tests/catalog/integration/test_partner_catalog_acceptance.py::test_partner_alpha_and_beta_api_sync_persist_full_catalog_and_reuse_idempotency_key` | FastAPI + PostgreSQL + controlled HTTP | Passed in main CI main CI |
| Beta nested `beta-v2` full catalog persisted via real adapter/service/API | Same parameterized Alpha/Beta test | FastAPI + PostgreSQL + controlled HTTP | Passed in main CI main CI |
| Equivalent Alpha/Beta envelopes yield equivalent canonical products and child entities | `test_equivalent_alpha_and_beta_envelopes_create_equivalent_canonical_entities` | FastAPI + PostgreSQL + controlled HTTP | Passed in main CI main CI |
| Idempotency-key repeat reuses run and creates no duplicate products | Full catalog sync test | FastAPI + PostgreSQL | Passed in main CI main CI |
| Newer partial update preserves omitted attributes/children | `test_partial_updates_explicit_null_empty_collections_malformed_records_and_stale_snapshot` | PostgreSQL | Passed in main CI main CI |
| Explicit null clears nullable description; explicit empty lists clear variants/modifiers | Same data-quality test | PostgreSQL | Passed in main CI main CI |
| Malformed product quarantined while valid product is ingested | Same data-quality test | PostgreSQL | Passed in main CI main CI |
| Older snapshot is recorded stale and cannot regress product state | Same data-quality test | PostgreSQL | Passed in main CI main CI |
| Timeout, 429, 503 retry; 401 is terminal | `test_partner_timeout_429_503_and_authentication_failure_classification` | HTTPX MockTransport + PostgreSQL | Passed in main CI main CI |
| Retry exhaustion, replay after partner recovery, replay idempotency and no duplicates | `test_retry_exhaustion_then_replay_recovers_once_without_duplicate_products` | FastAPI + PostgreSQL + controlled HTTP | Passed in main CI main CI |
| Unexpected merchant/store identity rejected before catalog writes | `test_unexpected_partner_merchant_or_store_identity_is_rejected_before_any_catalog_write` | FastAPI + PostgreSQL | Passed in main CI main CI |
| Product and completion outbox roll back together on commit failure | `test_catalog_products_and_completion_outbox_roll_back_together_on_commit_failure` | PostgreSQL fault injection | Passed in main CI main CI |
| Empty-history health returns null last-run status | `test_health_endpoint_returns_null_last_run_when_catalog_has_not_synced` | FastAPI + PostgreSQL | Passed in main CI main CI |
| Prometheus output parses and DB-derived metrics reconcile with PostgreSQL | `tests/catalog/operations/test_catalog_metrics_acceptance.py::test_metrics_endpoint_parses_and_reconciles_database_derived_catalog_and_webhook_series` | FastAPI + PostgreSQL + Prometheus text parser | Passed in main CI main CI |

The acceptance support module uses the real FastAPI app, Account 3's
`CatalogIngestionService`, the default Alpha/Beta adapter registry and the
real `PartnerHttpClient`. Only the HTTP transport is replaced by an
`httpx.MockTransport` reply queue. The tests use PostgreSQL models and the
Alembic-provisioned CI schema; no fake application service or public partner
network is used.

The acceptance scenarios above ran on a branch whose history and tree include
the merged partner implementation and integrated ingestion service. Required
modules no longer use `pytest.importorskip` guards. The main CI
run main CI passed 303 tests with no skips. The health regression returned
HTTP 200 and a null last-run status for an empty run list.


## Evidence categories

- **Unit/contract:** deterministic DTO, adapter and data-quality behaviour.
- **PostgreSQL integration:** real SQLAlchemy persistence against CI PostgreSQL
  after Alembic migrations. The main integrated acceptance suite passed in
  CI run main CI.
- **Redis integration:** existing generic outbox and rate-limit tests use CI
  Redis; the catalog partner fetch itself is synchronous and does not use
  Redis as a job queue.
- **Controlled partner HTTP:** the new catalog tests use HTTPX MockTransport
  with deterministic timeout/status/JSON fixtures. No public partner endpoint
  is contacted.
- **CI:** cite the exact commit/run. Main's pre-catalog baseline CI main CI
  passed 171 Python tests, 79% coverage and 20 Java tests. main exact-head
  CI main CI passed; main exact retargeted candidate CI main CI
  passed 254 Python tests, 82% coverage and 20 Java tests. Historical
  main exact final-head CI main CI passed 303 Python tests, 86% coverage,
  zero skips and 20 Java tests. main main CI run main CI passed
314 Python tests with 86% coverage; the run also passed Ruff, PostgreSQL,
Docker and Java worker quality checks. Current-main run main CI also passed
with the additional recovered-gauge parser regression. The newest current-main
run main CI also passed the migration-backfill and scheduler-log regression
cases along with all 315 Python tests.
- **Manual operational demonstration:** not performed. No production
  ingestion, live partner run or recovery drill is claimed.


## Recovery tests

| Requirement / behaviour | Test path | Test type | Evidence |
|---|---|---|---|
| Live run not recovered; dry-run is read-only | `tests/catalog/test_catalog_ingestion_recovery.py::test_unexpired_run_is_not_recovered_and_dry_run_is_read_only` | PostgreSQL integration | Passed in main CI run main CI |
| Expired run, partial/missing audit reconciliation, retry count, idempotency and no success delivery | `tests/catalog/test_catalog_ingestion_recovery.py::test_expired_run_reconciles_partial_audit_without_success_outbox_or_retry` | PostgreSQL integration | Passed in main CI run main CI |
| Two recovery attempts skip a row locked by another recovery process | `tests/catalog/test_catalog_ingestion_recovery.py::test_concurrent_recovery_attempt_skips_a_locked_run_then_recovers_it` | PostgreSQL locking | Passed in main CI run main CI |
| Two concurrent workers claim distinct expired runs | `tests/catalog/test_catalog_ingestion_recovery.py::test_two_parallel_recovery_workers_claim_distinct_expired_runs` | PostgreSQL concurrency | Passed in main CI run main CI |
| Heartbeat renewal protects a live run | `tests/catalog/test_catalog_ingestion_recovery.py::test_heartbeat_renews_live_run_and_recovery_leaves_it_alone` | PostgreSQL + heartbeat thread | Passed in main CI run main CI |
| A stale heartbeat loses the fence after recovery | `tests/catalog/test_catalog_ingestion_recovery.py::test_heartbeat_loses_fence_after_recovery_terminalizes_the_run` | PostgreSQL + heartbeat thread | Passed in main CI run main CI |
| Recovery commit failure rolls back all audit/status changes | `tests/catalog/test_catalog_ingestion_recovery.py::test_recovery_transaction_failure_rolls_back_run_and_audit_mutations` | PostgreSQL transaction integration | Passed in main CI run main CI |
| Lease TTL must exceed configured fetch budget | `tests/test_config.py::test_catalog_lease_ttl_must_exceed_fetch_budget_with_margin` | Settings validation | Passed in main CI run main CI |
| Migration 0008 assigns a five-minute grace lease to pre-existing processing rows and leaves terminal rows lease-free | `tests/catalog/test_catalog_migration.py::test_lease_migration_backfills_existing_processing_runs_with_grace_lease` | Isolated-schema PostgreSQL/Alembic integration | Passed in main CI run main CI |
| Successful zero-candidate recovery sweep emits an observable completion log | `tests/test_catalog_recovery_scheduler.py::test_recovery_scheduler_runs_immediately_then_waits_for_configured_interval` | Deterministic scheduler unit test | Passed in main CI run main CI |
| Existing RQ worker starts an immediate recovery sweep and uses the configured interval/batch size | `tests/test_catalog_recovery_scheduler.py::test_recovery_scheduler_runs_immediately_then_waits_for_configured_interval` | Deterministic scheduler unit test | Passed in main CI run main CI |
| Recovery scheduler logs transient DB failures and retries on next interval | `tests/test_catalog_recovery_scheduler.py::test_recovery_scheduler_survives_a_transient_failure_and_retries_next_interval` | Deterministic scheduler unit test | Passed in main CI run main CI |
| Recovered-run metric is emitted once with valid HELP/TYPE metadata and reconciled DB count | `tests/catalog/operations/test_catalog_metrics_acceptance.py::test_metrics_endpoint_parses_and_reconciles_database_derived_catalog_and_webhook_series` | FastAPI + PostgreSQL + Prometheus parser | Passed in main CI run main CI |

The migration also grants pre-existing processing rows a five-minute grace
lease. The existing RQ worker runs an automatic recovery sweep as well as
the operator CLI; no external scheduler service is required. Production
rollout still requires migration 0008, deployment of the API/worker revision
and a controlled recovery drill.
