# Catalog ingestion design

## 1. Scope and verified integration status

The latest code-bearing commit with full CI validation is
`c8cfc86ea3f2aa0c7c334a917b7bcfbb0a4dc205`; current main HEAD is the documentation-only follow-up
`b958c73809f13aafd624b794d88f7c85a5e71156`. It includes the catalog domain
and integrity migrations 0006/0007/0008, Alpha/Beta adapters, the partner HTTP
client and its explicitly best-effort timeout behaviour, synchronous catalog
ingestion, PostgreSQL persistence, retry/replay, completion outbox, catalog
metrics and lease-backed abandoned-run recovery.

**PR #13** (partner timeout budget) merged as
3d474eae4ae0a6de8b53382e7cf3739584ceeaa7. Exact-head CI
[48825207876](https://github.com/sharanyasharma8/integration-hub/actions/runs/48825207876)
passed both configured jobs.

**PR #12** (catalog ingestion engine) merged as
39868350158d1eb650e63e03ac2c0725edf20276. Its exact retargeted candidate
passed CI
[48825886331](https://github.com/sharanyasharma8/integration-hub/actions/runs/48825886331):
254 Python tests, 82% repository coverage, Ruff, PostgreSQL integration,
Docker checks, 20 Java tests and Java runtime image build.

**PR #9** (integrated Alpha/Beta acceptance, API/webhook regressions,
metrics/database reconciliation, demo setup security and documentation) is
merged. Its exact final-head CI
[48826983781](https://github.com/sharanyasharma8/integration-hub/actions/runs/48826983781)
passed 303 Python tests, 86% coverage, zero skips, 20 Java tests, Ruff,
PostgreSQL and Docker checks.

**PR #15** (abandoned-run recovery) is merged into main as
`f096bbc98794c52210972af04ffc5bf439e18a2a`. Its exact-head CI
[48969093285](https://github.com/sharanyasharma8/integration-hub/actions/runs/48969093285)
passed 314 Python tests, 86% coverage, Ruff, PostgreSQL and Docker checks, plus
20 Java tests. A post-merge audit then corrected the escaped-newline/duplicate
emission in its Prometheus gauge; mainline CI run 48972781170 passed 314 Python
tests at 86% coverage, Ruff, PostgreSQL/Docker checks and 20 Java tests.

The follow-up embedded-migration logging fix and structured scheduler-log
assertions passed on current main in CI run
[48977052423](https://github.com/sharanyasharma8/integration-hub/actions/runs/48977052423):
315 Python tests, 86% coverage, Ruff, PostgreSQL migration/backfill checks,
Docker, and 20 Java tests plus the runtime image build.

Alpha and Beta are deterministic simulated partners. No live partner traffic,
production merchant data, production deployment or production load test is
claimed.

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

The ORM models are registered through `app.models`. The canonical domain is
introduced by migration `0006_catalog_domain` and tightened by
`0007_catalog_integrity` on current `main`.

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

These DTO semantics are consumed by the merged Alpha/Beta adapters and
catalog ingestion service on `main`. The Account 4 end-to-end acceptance and
documentation layer is also merged through PR #9.

## 5. Partner adapter boundary

Partner Alpha and Partner Beta are **simulated partner systems**, not live
providers. Their adapters, HTTP client, canonical normalization and
deterministic fixtures are merged into `main` through PR #10.

- Alpha is a flat `alpha-v1` catalog contract.
- Beta is a nested `beta-v2` catalog contract.
- Both adapters normalize to the shared canonical DTO, including external
  merchant/store identity, decimal prices, child entities, availability,
  timestamps and field-presence information.
- Omitted modifier-option collections remain distinguishable from explicit
  empty arrays through the canonical Pydantic DTO's `model_fields_set`.
- The HTTP client performs one bounded request and returns safe failure
  classifications plus parsed Retry-After metadata. Retry orchestration
  belongs to the ingestion service.
- Deterministic local simulator routes are mounted at
  `/demo/partners/alpha/catalog` and `/demo/partners/beta/catalog` in
  development/demo mode. They are not live partner integrations.

## 6. Ingestion lifecycle

The merged catalog ingestion service implements the following workflow:

1. An authenticated owner configures a catalog connection against an owned
   Merchant and Store. Partner endpoint URLs remain server-configured.
2. A sync request reserves an Idempotency-Key in PostgreSQL before partner
   HTTP begins.
3. The selected adapter performs one bounded partner request and normalizes
   the response to the canonical snapshot DTO.
4. The service validates adapter identity, external merchant/store identity
   and schema version before any product persistence.
5. Records are quality-checked and applied in PostgreSQL savepoints.
   Rejected and failed records receive durable audit outcomes while
   independent valid records continue.
6. Final catalog writes, record audit rows, terminal run status and eligible
   completion outbox rows are committed atomically.
7. Product/run history, quarantine, health and bounded metrics expose the
   resulting state.

The catalog sync API remains synchronous. The merged recovery implementation
adds lease renewal and fencing to live sync/replay requests, plus an
immediate-and-periodic recovery sweep hosted by the existing RQ worker. The
sweep is independent of the webhook job queue and uses PostgreSQL
`FOR UPDATE SKIP LOCKED`; it is not a catalog ingestion worker and does not
retry partner requests. Target environments must deploy migration 0008 and
the matching API/RQ worker revision before the recovery feature is available.

## 7. Idempotency and duplicate handling

The schema provides these constraints:

- A run idempotency key is unique within an Integration.
- A product external ID is unique within an Integration.
- Category, variant, modifier-group and modifier-option external IDs are
  unique within their corresponding Integration/product/group scope.

The merged PR #12 implementation consumes these constraints through a durable
Idempotency-Key reservation and database upserts. A repeated key with the
same connection identity returns the previously reserved logical run; reuse
against a different connection identity conflicts. Identical duplicate source
rows are no-ops after one accepted occurrence, while all records in a
conflicting duplicate-ID group are quarantined. Repeated catalog content can
be recorded as unchanged. These behaviours are present in main and were
covered by the PostgreSQL-backed PR #12 candidate CI run 48825886331.

## 8. Out-of-order updates

`CatalogProduct` and `ProductVariant` include nullable
`source_updated_at` fields. `CatalogConnection` includes
`last_sync_at` and `last_successful_sync_at`.

These columns provide places to persist source and synchronization timestamps.
The merged catalog ingestion service compares effective source timestamps,
prevents older updates from overwriting newer product state, treats equal
timestamps with identical effective content as unchanged, and rejects
equal-timestamp conflicts. PostgreSQL row locking serializes concurrent updates. A response
without a source timestamp uses the service's documented fallback timestamp;
this behaviour should not be confused with a source-provided ordering signal.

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

The merged PR #12 implementation populates per-record audit outcomes and
exposes a paginated quarantine API.

## 10. Partner retry and replay

The merged catalog ingestion service implements bounded synchronous partner fetches.
Defaults in `app/core/config.py` are:
- `CATALOG_SYNC_OVERALL_TIMEOUT_SECONDS=30`
- `CATALOG_SYNC_MAX_ATTEMPTS=3`
- `CATALOG_SYNC_RETRY_BASE_DELAY_SECONDS=0.25`
- `CATALOG_SYNC_RETRY_MAX_DELAY_SECONDS=3.0`

The partner HTTP client enforces phase timeouts, a response body cap and an
absolute per-request wall-clock deadline. The service passes the remaining
fetch budget to the client. The overall setting bounds partner fetching and
backoff; it is not a hard deadline for all subsequent database persistence.

Backoff uses exponential delay and random jitter. A valid partner
`Retry-After` value is a minimum and is **not clipped to the configured
exponential-backoff maximum**. If that required wait cannot fit within the
remaining synchronous budget, the run fails with
`partner_retry_deferred` and records `retry_not_before`. Manual replay is
rejected until that time; it cannot bypass a partner's requested minimum.
After the due time, replay may initiate a new bounded request.

Failure classification:
- Network/connect/read/write/pool timeout, HTTP 408/425 and 5xx are transient.
- HTTP 429 is `rate_limited`; a valid Retry-After is honoured or deferred.
- HTTP 401 and 403 are authentication/authorization failures and are not
  retried.
- Other 4xx, malformed JSON/content type/oversize bodies and unsupported
  schema versions are terminal.

Run-level safe error codes include `partner_transient_failure`,
`partner_rate_limited`, `partner_retry_deferred`,
`partner_authentication_failure`, `partner_authorization_failure`,
`partner_malformed_response`, `unsupported_partner_schema`,
`partner_http_error`, `catalog_sync_timeout`,
`merchant_identity_mismatch`, `store_identity_mismatch`,
`partner_type_mismatch` and `partner_schema_version_mismatch`.

The sync route requires a non-whitespace `Idempotency-Key` of 1–255
characters. The repository reserves the key before partner I/O; reuse with
the same connection identity returns the existing run, while a different
partner/schema/merchant/store fingerprint conflicts. Replay is also
rate-limited and creates a new run linked with `replay_of_run_id`. A stored
snapshot is re-normalized and applied without changing the original run; a
transport failure without a stored snapshot triggers a fresh bounded fetch.
Repeated replay of the same original returns the already-reserved replay run.

## 11. Catalog persistence and outbound webhook outbox

For each canonical source record, the ingestion service opens a PostgreSQL nested transaction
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
after rolling back catalog/outbox writes. The exact PR #9 CI run 48826983781 passed the corresponding transaction-
failure regression together with the real Alpha/Beta adapter acceptance.

## 12. Observability

Main exposes HTTP, webhook and catalog metrics through `GET /api/v1/metrics`;
production requires `X-Metrics-Token`. PR #12 added:
- `integrationhub_catalog_ingestion_duration_seconds{partner_type,status}` histogram.
- `integrationhub_catalog_partner_request_duration_seconds{partner_type,outcome}` histogram.
- `integrationhub_catalog_partner_retries_total{partner_type,classification}` counter.
- `integrationhub_catalog_ingestion_runs_total{partner_type,status}` DB-derived gauge.
- `integrationhub_catalog_ingestion_records_total{partner_type,outcome}` DB-derived gauge.
- `integrationhub_catalog_sync_retries_total{partner_type}` DB-derived gauge.
- `integrationhub_catalog_rejected_records_total{partner_type}` DB-derived gauge.
- `integrationhub_catalog_unmapped_categories_total{partner_type}` DB-derived gauge.
- PR #15 adds `integrationhub_catalog_abandoned_runs_recovered_total`, a
  database-derived gauge for runs terminalized by lease recovery.

The database-derived gauges query PostgreSQL at scrape time. All labels are
bounded partner/status/outcome/classification values. No product, merchant,
store, integration or run IDs or raw error messages are used as labels.

The merged catalog metric formatter uses real newline delimiters and fixes
the previously identified webhook exposition defect. PR #9's Prometheus text
parser regression and database reconciliation test passed in exact-head CI
run 48826983781.

## 13. Limitations and next acceptance boundary

The catalog domain, adapters and synchronous ingestion implementation are
merged into main. The Account 4 acceptance/documentation PR #9 is merged; its final exact-head
CI run 48826983781 passed 303 Python tests, zero skips and 86% coverage, plus
20 Java tests and the Docker/Ruff/PostgreSQL checks.

The following operational/product limitations remain:

- **Abandoned processing runs:** migration 0008 adds a database-backed
  lease expiry and UUID fencing token. Sync/replay renew on a separate session;
  product/outbox persistence and failure finalization lock the run using the
  expected unexpired token. The recovery service uses PostgreSQL
  `FOR UPDATE SKIP LOCKED`, atomically terminalizes expired runs as failed,
  reconciles record audit counts, preserves retry count and does not emit a
  completion event or automatically retry the partner. The operator entry
  point is `scripts/recover_abandoned_catalog_runs.py`. The existing RQ
  worker executes a bounded recovery sweep at startup and every 60 seconds by
  default; multiple replicas are safe through `SKIP LOCKED`. CI exercises
  PostgreSQL concurrency and rollback. Production operation still requires
  migration 0008, deployment of the RQ worker revision and a controlled
  recovery drill.
- **Partner timeout:** the HTTP client performs best-effort timeout detection
  and constrains default HTTP/1.1 response-body reads by remaining budget.
  Connect, request-write and response-header operations use inactivity
  timeouts initially capped by the budget; a peer can trickle headers beyond
  the nominal total budget before the overrun is detected. This is not hard
  wall-clock cancellation.
- **Snapshot semantics:** products absent from a later partner response are
  not automatically deleted or deactivated. The contract is upsert/patch;
  deletion requires an explicit partner completeness contract.
- **Category management:** unmapped categories are observable, but canonical
  mapping and operator mutation endpoints remain outside the implemented scope.
- **Data retention:** raw partner envelopes and source records are persisted;
  a retention/minimization policy still needs a product and operations decision.
- **Provisioning:** the catalog connection workflow expects an existing
  merchant/store; dedicated self-service provisioning routes are not included.
- **Deployment/verification:** no live partner endpoint, production merchant
  traffic, production load test, Render deployment or manual recovery drill is
  claimed.

PR #15 is merged; its exact-head CI run 48969093285 passed 314 Python tests
at 86% coverage, Ruff, PostgreSQL and Docker checks, plus 20 Java tests. The
target environment still needs migration 0008, the matching API/RQ worker
revision, confirmation that the periodic recovery loop is running, and a
controlled PostgreSQL recovery drill.

