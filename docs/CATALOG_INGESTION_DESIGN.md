# Catalog ingestion design

## 1. Scope and implementation status

This document distinguishes merged main from the open catalog integration PR
stack. The verified main commit is
`5809138b84a2ae964751f12486328513cbecf6ae`; it includes the catalog domain,
migration 0006 and partner-neutral canonical DTOs.

The additional implementation is split across:
- [PR #11](https://github.com/sharanyasharma8/integration-hub/pull/11):
  migration `0007_catalog_integrity`, required external merchant/store
  identity fields, product-to-connection/category composite constraints and
  nullable variant/option availability. Its CI passed 93 Python tests.
- [PR #10](https://github.com/sharanyasharma8/integration-hub/pull/10):
  Alpha/Beta adapters, partner HTTP client, deterministic simulator routes and
  fixture contracts. Its source CI passed 153 Python tests (one skipped).
  PR #10 targets PR #11.
- [PR #12](https://github.com/sharanyasharma8/integration-hub/pull/12):
  synchronous ingestion service/API, record-level persistence, retry/replay,
  outbox notification intents and catalog metrics. Its current head
  `e27704d5294cc2ec773ca7972b94ffa0589844eb` passes CI run 48790136702: 135 Python tests passed, 4 skipped,
  80% coverage and 20 Java tests passed. The earlier transaction-counter and
  omitted-child-availability failures have been corrected. PR #12 still
  targets main, not PR #10.

Account 4's acceptance implementation is in draft [PR #9]
(https://github.com/sharanyasharma8/integration-hub/pull/9), head
`7485797a47e7b46cdb9c8a3a1a2133c734b6c5b8`. CI run 48789752951 passed 92 Python tests, skipped 13 catalog
acceptance cases because their upstream modules are not in main, reported 83%
coverage and passed 20 Java tests. This is not end-to-end catalog acceptance.

None of PRs #10, #11 or #12 is merged into main. The required dependency order
is PR #11 -> PR #10 -> PR #12 -> PR #9. PR #12 still needs to be rebased onto
PR #10, then its health and failed-run counter defects must be resolved before
the Account 4 catalog acceptance tests can execute.


## 2. Verified platform overview

FastAPI serves authentication, integration management, API-key management,
webhook registration, event triggering, health and metrics routes.
PostgreSQL is the durable source of truth for users, integrations, catalog
entities, webhook subscriptions, delivery attempts and outbox state.
Redis/RQ transports webhook delivery jobs and stores rate-limit counters.
The Python worker dispatches due outbox rows and processes webhook deliveries.
The optional Java worker implements the webhook-delivery contract, not catalog
ingestion.

### Existing outbound event flow

```mermaid
flowchart LR
    Client[Integration client] -->|API key and idempotency key| API[FastAPI]
    API -->|commit delivery intent| DB[(PostgreSQL)]
    DB -->|due pending rows| Dispatcher[Outbox dispatcher]
    Dispatcher -->|enqueue| Redis[(Redis / RQ)]
    Redis --> Worker[Delivery worker]
    Worker -->|claim lease and record result| DB
    Worker -->|signed HTTP request| Receiver[Webhook receiver]
```

## 3. Canonical catalog model

The ORM models are registered through `app.models` and created by migration
`0006_catalog_domain`.

| Entity / table | Relationship and key guarantees | Important fields |
|---|---|---|
| `Merchant` / `merchants` | Belongs to a user; unique `(owner_id, external_merchant_id)` | External merchant ID, name, timestamps |
| `Store` / `stores` | Belongs to a merchant; unique `(merchant_id, external_store_id)`; unique `(id, merchant_id)` supports composite FK | Name, currency code, active flag |
| `CatalogConnection` / `catalog_connections` | One per Integration; composite FK `(store_id, merchant_id)` references the matching Store | Partner type/version, enabled flag, last sync and last successful sync times |
| `CatalogCategory` / `catalog_categories` | Scoped to Integration; unique `(integration_id, external_category_id)` | External name/ID, optional canonical category key, mapped flag |
| `CatalogProduct` / `catalog_products` | Scoped unique `(integration_id, external_product_id)`; belongs to Store; optional category | Name, description, Numeric price, currency, availability, source timestamp, content hash |
| `ProductVariant` / `product_variants` | Child of Product; unique `(product_id, external_variant_id)` | Name, SKU, optional price override, availability, source timestamp |
| `ModifierGroup` / `modifier_groups` | Child of Product; unique `(product_id, external_group_id)` | Required flag and min/max selection constraints |
| `ModifierOption` / `modifier_options` | Child of ModifierGroup; unique `(modifier_group_id, external_option_id)` | Name, Decimal price adjustment, availability |
| `CatalogIngestionRun` / `catalog_ingestion_runs` | Scoped unique `(integration_id, request_idempotency_key)`; optional self-reference to replayed run | Schema version, payload hash, status, timestamps, aggregate counts, error info |
| `CatalogIngestionRecord` / `catalog_ingestion_records` | Child of Run; unique `(run_id, record_index)` | External product ID, outcome, raw record, validation errors, processing timestamps |

### Important database checks

- Store currency and product currency codes have a three-character length check.
- Product price must be non-negative; product availability is constrained to
  the supported status set.
- Product content hashes must be 64 characters.
- A category marked mapped must have a canonical category key.
- Variant price overrides must be non-negative when present.
- Modifier selection minimum must be non-negative and maximum must be at
  least the minimum.
- Ingestion run counts must be non-negative. Run status is constrained to
  `pending`, `processing`, `completed`, `completed_with_errors`,
  `failed`, or `cancelled`.
- Record outcomes are constrained to `created`, `updated`, `unchanged`,
  `stale`, `rejected`, `failed`, or `skipped`.

The unique constraints are database-level guards against duplicate external
identities within their documented scope. They do not replace an upsert or
idempotency service.

## 4. Shared DTO and partial-update contract

`app.schemas.catalog` provides the partner-neutral DTOs:
`CanonicalCatalogSnapshot`, `CanonicalCatalogRecord`, `CanonicalProduct`,
`CanonicalVariant`, `CanonicalModifierGroup`, `CanonicalModifierOption`
and `CanonicalAdapterError`.

`CanonicalProduct.present_fields` is authoritative:

- A mutable field omitted from the source payload and absent from
  `present_fields` means **leave the persisted value unchanged**.
- A field included in `present_fields` with a null value is an explicit clear
  where that field is nullable.
- A field included with an empty list is an explicitly supplied empty
  collection; it is distinct from null.
- The validator rejects declarations that do not match the actual supplied
  keys. Non-nullable fields cannot be explicitly cleared.

A whole-snapshot shape/contract error fails snapshot validation. An invalid
individual record can be represented with its `raw_payload`, no canonical
product, and structured adapter errors so a later workflow can quarantine
that record without discarding other valid records.

These are DTO semantics. PR #12 contains the service that applies them to
persisted rows, but it is not merged into main and its integration acceptance
is still pending.

## 5. Partner adapter boundary

Partner Alpha and Partner Beta are **simulated partner systems**, not live
providers. Their adapter implementation is currently proposed in
[PR #10](https://github.com/sharanyasharma8/integration-hub/pull/10):

- Alpha is a flat `alpha-v1` catalog contract.
- Beta is a nested `beta-v2` catalog contract.
- The adapters normalize their different payload shapes to the shared
  canonical DTO, including decimal prices, variants, modifier groups,
  availability, timestamps and field-presence information.
- Deterministic fixtures and opt-in local simulator routes are included in
  that PR. The simulator routes are not production partner integrations.

Until PR #10 is merged, those adapter modules and simulator routes are not
available on `main`. There is no catalog partner endpoint in the current
main OpenAPI contract.

## 6. Intended ingestion lifecycle

The target responsibility flow is shown below. Only the domain and DTO layer
are implemented on the unmerged PR #12 branch; the integrated stack remains
pending because PR #12 is not yet rebased onto PR #10.

```mermaid
flowchart TD
    Partner[Simulated Alpha or Beta] --> Transport[Partner HTTP client]
    Transport --> Adapter[Partner-specific adapter]
    Adapter --> DTO[Canonical catalog DTO]
    DTO --> Validate[Whole-snapshot and record validation]
    Validate -->|valid records| Persist[Catalog persistence workflow]
    Validate -->|invalid records| Quarantine[Ingestion record rejection details]
    Persist --> Run[Run counters and history]
    Quarantine --> Run
    Run --> Metrics[Catalog metrics]
```

The required complete workflow must define where a run is created, when it
moves through its status lifecycle, how record outcomes are committed, and
how a partial result is distinguished from a fully failed run. Do not infer
these behaviours from the existence of the run and record tables.

## 7. Idempotency and duplicate handling

The schema provides these constraints:

- A run idempotency key is unique within an Integration.
- A product external ID is unique within an Integration.
- Category, variant, modifier-group and modifier-option external IDs are
  unique within their corresponding Integration/product/group scope.

No current `main` workflow consumes these constraints as an idempotent
ingestion algorithm. It remains necessary to define and test:
- Whether a repeated request with the same idempotency key and same payload
  returns the original run, and how a conflicting payload is handled.
- Whether a repeated snapshot uses a new run and records products as
  unchanged.
- How duplicate source records inside one snapshot are resolved.
- How parent and child records are upserted without creating duplicates.

Do not describe the schema constraints alone as proof that repeated
ingestion is idempotent.

## 8. Out-of-order updates

`CatalogProduct` and `ProductVariant` include nullable
`source_updated_at` fields. `CatalogConnection` includes
`last_sync_at` and `last_successful_sync_at`.

These columns provide places to persist source and synchronization timestamps.
No current `main` workflow compares incoming timestamps and rejects stale
updates. The `stale` record outcome is an allowed database value, not evidence
that stale-write protection is implemented. Account 3's workflow must define
the ordering source, equality rule, null-timestamp behaviour and concurrency
boundary, then test older snapshots against newer persisted product state.

## 9. Validation, quarantine and data retention

The schema can retain:
- A source snapshot in `catalog_ingestion_runs.raw_catalog_snapshot`.
- A source record in `catalog_ingestion_records.raw_record`.
- Structured validation details in `catalog_ingestion_records.validation_errors`.
- Run-level diagnostic information in `catalog_ingestion_runs.error_info`.

These are JSONB database columns, not permission to log full partner payloads.
Restrict database access and define retention/deletion controls before storing
real partner or customer data. Application logs must never contain secrets,
authorization headers or complete raw partner payloads.

The tables support inspection of rejected/failed records, but the service that
populates quarantine outcomes is not yet integrated on `main`.

## 10. Partner retry and replay

PR #12 implements bounded synchronous partner fetches. Defaults in
`app/core/config.py` are:
- `CATALOG_SYNC_OVERALL_TIMEOUT_SECONDS=30`
- `CATALOG_SYNC_MAX_ATTEMPTS=3`
- `CATALOG_SYNC_RETRY_BASE_DELAY_SECONDS=0.25`
- `CATALOG_SYNC_RETRY_MAX_DELAY_SECONDS=3.0`

Partner HTTP defaults are connect 3 seconds, read 10 seconds, write 5
seconds, pool 3 seconds and a 1 MiB response body cap. One sync executes an
initial request plus at most two retries within the overall deadline.
Backoff uses exponential base delay, bounded random jitter and valid
Retry-After guidance capped at 3 seconds.

Failure classification:
- Network/connect/read/write/pool timeout, HTTP 408/425 and 5xx are transient.
- HTTP 429 is `rate_limited`; a valid Retry-After is honoured within the cap.
- HTTP 401 and 403 are authentication/authorization failures and are not
  retried.
- Other 4xx, malformed JSON/content type/oversize bodies and unsupported
  schema versions are terminal.

Run-level safe error codes include `partner_transient_failure`,
`partner_rate_limited`, `partner_authentication_failure`,
`partner_authorization_failure`, `partner_malformed_response`,
`unsupported_partner_schema`, `partner_http_error`,
`catalog_sync_timeout`, `merchant_identity_mismatch`,
`store_identity_mismatch`, `partner_type_mismatch` and
`partner_schema_version_mismatch`.

The sync route requires an `Idempotency-Key`. The repository reserves the key
before partner I/O; reuse with the same connection identity returns the
existing run, while a different partner/schema/merchant/store fingerprint
conflicts. The request is synchronous and bounded; PR #12 does not introduce
a catalog background worker.

Replay creates a new run linked with `replay_of_run_id` and a deterministic
key `replay-{original_run_id}`. When the original run has a stored JSON
snapshot, the selected adapter re-normalizes and applies that source envelope.
Transport failures with no stored snapshot trigger a new bounded fetch from
the current configured endpoint. Repeating replay of the same original returns
the already-reserved replay run.

Important recovery limit: run reservation commits before partner I/O. If the
API process terminates after reservation and before finalization, a run can
remain in `processing`. PR #12 has no stale-processing reaper or background
recovery scheduler; operators must not assume that such a run self-heals.

These are PR #12 branch semantics, not merged or fully accepted behaviour.
Its latest CI run 48790136702 is green, including the transaction-failure
counter regression. Integrated Alpha/Beta acceptance remains unverified
because PR #12 is not based on PR #10.

## 11. Catalog persistence and outbound webhook outbox

For each canonical source record, PR #12 opens a PostgreSQL nested transaction
(savepoint), applies product/category/variant/modifier changes, inserts the
corresponding CatalogIngestionRecord and flushes. A product validation
rejection or isolated database write error is audited and does not discard
other independent records. Final run counts/status and accepted catalog
writes are committed together.

The `catalog.sync.completed` notification intent is created through the
existing WebhookDeliveryRepository only when at least one record outcome
succeeded. Its bounded payload contains integration/run identifiers, status,
aggregate counts and completion time, not product data or raw snapshots.
The outbox row is added in the same SQLAlchemy session and final transaction
as catalog products, record audit rows and the terminal run status.

A successful notification intent must not survive rollback of that
transaction. A transaction-level commit exception is caught and the service attempts to
persist a failed run and failed record audit outcomes in a separate transaction
after rolling back catalog/outbox writes. The latest PR #12 CI run 48790136702
passed the corresponding regression. This remains branch evidence until the
stack is rebased and integrated with the real adapters.

## 12. Observability

Main exposes HTTP and webhook metrics through `GET /api/v1/metrics`;
production requires `X-Metrics-Token`. PR #12 adds:
- `integrationhub_catalog_ingestion_duration_seconds{partner_type,status}` histogram.
- `integrationhub_catalog_partner_request_duration_seconds{partner_type,outcome}` histogram.
- `integrationhub_catalog_partner_retries_total{partner_type,classification}` counter.
- `integrationhub_catalog_ingestion_runs_total{partner_type,status}` DB-derived gauge.
- `integrationhub_catalog_ingestion_records_total{partner_type,outcome}` DB-derived gauge.
- `integrationhub_catalog_sync_retries_total{partner_type}` DB-derived gauge.
- `integrationhub_catalog_rejected_records_total{partner_type}` DB-derived gauge.
- `integrationhub_catalog_unmapped_categories_total{partner_type}` DB-derived gauge.

The database-derived gauges query PostgreSQL at scrape time. All labels are
bounded partner/status/outcome/classification values. No product, merchant,
store, integration or run IDs or raw error messages are used as labels.

The custom metric formatter in PR #12 uses real newline delimiters and fixes
the previously identified webhook exposition defect. PR #9 includes a
Prometheus text parser regression and database reconciliation test, but that
test is currently skipped on the main-based PR #9 branch until the upstream
route/partner stack is integrated. It has not yet produced an acceptance pass.

## 13. Limitations and next acceptance boundary

The source implementation is ahead of main, but final acceptance remains
incomplete:
- Main contains the catalog domain/DTO migration 0006 only.
- PR #11 migration 0007 and external identity/composite ownership correction
  passed branch CI but are unmerged.
- PR #10 Alpha/Beta adapters passed branch CI but are unmerged.
- PR #12 contains ingestion routes/service/metrics and its latest CI is green
  (135 Python passed, 4 skipped, 80% coverage, 20 Java passed). The Account 4
  no-run health regression has not yet executed against that route.
- PR #12 still targets main and does not include PR #10 as an ancestor.
  Rebase/retarget it before testing the actual adapter/service combination.
- PR #9 acceptance modules are present, but 13 catalog test cases were
  skipped in its latest green main-based CI.
- No live partner endpoints, production merchant traffic, production load
  test or manual recovery drill is claimed.

The implementation becomes an accepted end-to-end design only after the PRs
merge in dependency order, the 13 catalog acceptance cases execute against
the integrated PostgreSQL schema, Prometheus output parses, and DB metrics
reconcile to persisted facts.
