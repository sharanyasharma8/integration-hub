# Catalog ingestion design

## 1. Scope and implementation status

This document reflects \`main\` commit
\`5809138b84a2ae964751f12486328513cbecf6ae\` (11 December 2026).

The catalog **domain and persistence contract are implemented**:
- Merchant and store ownership entities.
- One catalog connection per generic Integration.
- Canonical category, product, variant and modifier entities.
- Durable ingestion-run and per-record outcome entities.
- Versioned, partner-neutral Pydantic DTOs.
- Additive PostgreSQL migration \`0006_catalog_domain\`.

The Partner Alpha/Beta adapters and deterministic simulator code are in open
[draft PR #10](https://github.com/sharanyasharma8/integration-hub/pull/10);
they are not yet part of \`main\`.

The partner-to-database ingestion service/API, retry/replay orchestration and
catalog-specific operational metrics are not present on this \`main\` commit.
Account 3 owns that integration. This distinction is important: the current
database schema provides constraints and storage structures, but does not by
itself execute ingestion, retries, replay, or emit catalog metrics.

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

\`\`\`mermaid
flowchart LR
    Client[Integration client] -->|API key and idempotency key| API[FastAPI]
    API -->|commit delivery intent| DB[(PostgreSQL)]
    DB -->|due pending rows| Dispatcher[Outbox dispatcher]
    Dispatcher -->|enqueue| Redis[(Redis / RQ)]
    Redis --> Worker[Delivery worker]
    Worker -->|claim lease and record result| DB
    Worker -->|signed HTTP request| Receiver[Webhook receiver]
\`\`\`

## 3. Canonical catalog model

The ORM models are registered through \`app.models\` and created by migration
\`0006_catalog_domain\`.

| Entity / table | Relationship and key guarantees | Important fields |
|---|---|---|
| \`Merchant\` / \`merchants\` | Belongs to a user; unique \`(owner_id, external_merchant_id)\` | External merchant ID, name, timestamps |
| \`Store\` / \`stores\` | Belongs to a merchant; unique \`(merchant_id, external_store_id)\`; unique \`(id, merchant_id)\` supports composite FK | Name, currency code, active flag |
| \`CatalogConnection\` / \`catalog_connections\` | One per Integration; composite FK \`(store_id, merchant_id)\` references the matching Store | Partner type/version, enabled flag, last sync and last successful sync times |
| \`CatalogCategory\` / \`catalog_categories\` | Scoped to Integration; unique \`(integration_id, external_category_id)\` | External name/ID, optional canonical category key, mapped flag |
| \`CatalogProduct\` / \`catalog_products\` | Scoped unique \`(integration_id, external_product_id)\`; belongs to Store; optional category | Name, description, Numeric price, currency, availability, source timestamp, content hash |
| \`ProductVariant\` / \`product_variants\` | Child of Product; unique \`(product_id, external_variant_id)\` | Name, SKU, optional price override, availability, source timestamp |
| \`ModifierGroup\` / \`modifier_groups\` | Child of Product; unique \`(product_id, external_group_id)\` | Required flag and min/max selection constraints |
| \`ModifierOption\` / \`modifier_options\` | Child of ModifierGroup; unique \`(modifier_group_id, external_option_id)\` | Name, Decimal price adjustment, availability |
| \`CatalogIngestionRun\` / \`catalog_ingestion_runs\` | Scoped unique \`(integration_id, request_idempotency_key)\`; optional self-reference to replayed run | Schema version, payload hash, status, timestamps, aggregate counts, error info |
| \`CatalogIngestionRecord\` / \`catalog_ingestion_records\` | Child of Run; unique \`(run_id, record_index)\` | External product ID, outcome, raw record, validation errors, processing timestamps |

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
  \`pending\`, \`processing\`, \`completed\`, \`completed_with_errors\`,
  \`failed\`, or \`cancelled\`.
- Record outcomes are constrained to \`created\`, \`updated\`, \`unchanged\`,
  \`stale\`, \`rejected\`, \`failed\`, or \`skipped\`.

The unique constraints are database-level guards against duplicate external
identities within their documented scope. They do not replace an upsert or
idempotency service.

## 4. Shared DTO and partial-update contract

\`app.schemas.catalog\` provides the partner-neutral DTOs:
\`CanonicalCatalogSnapshot\`, \`CanonicalCatalogRecord\`, \`CanonicalProduct\`,
\`CanonicalVariant\`, \`CanonicalModifierGroup\`, \`CanonicalModifierOption\`
and \`CanonicalAdapterError\`.

\`CanonicalProduct.present_fields\` is authoritative:

- A mutable field omitted from the source payload and absent from
  \`present_fields\` means **leave the persisted value unchanged**.
- A field included in \`present_fields\` with a null value is an explicit clear
  where that field is nullable.
- A field included with an empty list is an explicitly supplied empty
  collection; it is distinct from null.
- The validator rejects declarations that do not match the actual supplied
  keys. Non-nullable fields cannot be explicitly cleared.

A whole-snapshot shape/contract error fails snapshot validation. An invalid
individual record can be represented with its \`raw_payload\`, no canonical
product, and structured adapter errors so a later workflow can quarantine
that record without discarding other valid records.

These are DTO semantics. The service that applies these semantics to persisted
rows is not yet present on \`main\`.

## 5. Partner adapter boundary

Partner Alpha and Partner Beta are **simulated partner systems**, not live
providers. Their adapter implementation is currently proposed in
[PR #10](https://github.com/sharanyasharma8/integration-hub/pull/10):

- Alpha is a flat \`alpha-v1\` catalog contract.
- Beta is a nested \`beta-v2\` catalog contract.
- The adapters normalize their different payload shapes to the shared
  canonical DTO, including decimal prices, variants, modifier groups,
  availability, timestamps and field-presence information.
- Deterministic fixtures and opt-in local simulator routes are included in
  that PR. The simulator routes are not production partner integrations.

Until PR #10 is merged, those adapter modules and simulator routes are not
available on \`main\`. There is no catalog partner endpoint in the current
main OpenAPI contract.

## 6. Intended ingestion lifecycle

The target responsibility flow is shown below. Only the domain and DTO layer
are currently merged; the orchestration nodes are pending Account 3.

\`\`\`mermaid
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
\`\`\`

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

No current \`main\` workflow consumes these constraints as an idempotent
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

\`CatalogProduct\` and \`ProductVariant\` include nullable
\`source_updated_at\` fields. \`CatalogConnection\` includes
\`last_sync_at\` and \`last_successful_sync_at\`.

These columns provide places to persist source and synchronization timestamps.
No current \`main\` workflow compares incoming timestamps and rejects stale
updates. The \`stale\` record outcome is an allowed database value, not evidence
that stale-write protection is implemented. Account 3's workflow must define
the ordering source, equality rule, null-timestamp behaviour and concurrency
boundary, then test older snapshots against newer persisted product state.

## 9. Validation, quarantine and data retention

The schema can retain:
- A source snapshot in \`catalog_ingestion_runs.raw_catalog_snapshot\`.
- A source record in \`catalog_ingestion_records.raw_record\`.
- Structured validation details in \`catalog_ingestion_records.validation_errors\`.
- Run-level diagnostic information in \`catalog_ingestion_runs.error_info\`.

These are JSONB database columns, not permission to log full partner payloads.
Restrict database access and define retention/deletion controls before storing
real partner or customer data. Application logs must never contain secrets,
authorization headers or complete raw partner payloads.

The tables support inspection of rejected/failed records, but the service that
populates quarantine outcomes is not yet integrated on \`main\`.

## 10. Partner retry and replay

The existing outbound webhook worker has its own bounded retry policy. It
retries network/connect/read errors and HTTP 408, 425, 429 and 5xx with
exponential delay and bounded jitter; non-retryable responses exhaust/fail
without another automatic delivery attempt. This policy applies only to
outbound webhook delivery.

Catalog partner retry orchestration is not yet present on \`main\`. The
Account 2 adapter client in PR #10 is a one-shot bounded HTTP request; its
documentation explicitly leaves retry orchestration to Account 3. Therefore,
no catalog retry count, backoff schedule, retry-after rule, exhaustion status
or replay route/command is claimed here.

The \`replay_of_run_id\` foreign key records a possible run lineage. It does not
implement replay. A replay workflow must specify which source snapshot is
used, how new and original run IDs relate, and how duplicate product creation
and stale data overwrite are prevented.

## 11. Catalog persistence and outbound webhook outbox

The existing event API commits webhook delivery intent rows in PostgreSQL
before the worker dispatcher enqueues jobs to Redis/RQ. The database is the
durable source of truth for those pending delivery rows.

\`\`\`mermaid
flowchart LR
    Client[Integration client] --> EventAPI[Existing event trigger API]
    EventAPI -->|transaction commits delivery intent| Outbox[(webhook_deliveries)]
    Outbox --> Dispatcher[Outbox dispatcher]
    Dispatcher --> Redis[(Redis / RQ)]
    Redis --> Worker[Python or Java delivery worker]
    Worker --> Receiver[Webhook receiver]
\`\`\`

Catalog persistence is not yet connected to event creation on \`main\`. It is
not established that product/run writes and an outbound catalog webhook
delivery intent share one SQLAlchemy transaction. Do not claim atomic
catalog-plus-outbox behaviour until the workflow creates both in the same
session/transaction and rollback tests prove it.

## 12. Observability

Current \`main\` exposes HTTP request counters/duration, webhook queue depth,
and database-derived webhook delivery counts, retry attempts and average
delivery duration through \`GET /api/v1/metrics\`. Production requires
\`X-Metrics-Token\`.

Catalog partner-request count/latency/outcomes, ingestion-run counts,
product outcomes, rejected-record counts, retry attempts, ingestion duration
and unmapped-category metrics are not yet present. Account 3 owns the shared
metrics integration. New metrics must use low-cardinality labels only (for
example partner type, status class and ingestion outcome), never product,
merchant, store or run IDs or raw error messages.

## 13. Limitations and next acceptance boundary

At current \`main\`:
- Canonical catalog schema, migration and DTO contracts are implemented and
  PostgreSQL-tested.
- Account 2's simulated Alpha/Beta adapters are in open PR #10 and have
  passing branch CI, but are not merged.
- Account 3's orchestration workflow, catalog routes, retry/replay controls and
  catalog metrics are not yet integrated.
- No end-to-end partner-to-database ingestion or catalog metric/database
  reconciliation result is claimed.
- No live partner, production merchant or production-traffic integration is
  claimed.

The design becomes an implemented end-to-end design once the adapter and
workflow PRs merge, the diagrams are updated to actual classes/routes, and
the acceptance tests prove persisted outcomes and recovery semantics.
