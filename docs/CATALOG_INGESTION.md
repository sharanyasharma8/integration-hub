# Catalog ingestion contract

## HTTP routes and DTOs

All catalog routes require an authenticated user and verify ownership of the target Integration. Partner endpoints and credentials are deployment configuration; callers cannot choose an arbitrary destination.

| Method | Path | Request | Response |
|---|---|---|---|
| PUT | `/api/v1/integrations/{integration_id}/catalog-connection` | `CatalogConnectionRequest`: `merchant_id`, `store_id`, `partner_type`, `is_enabled` (default true); extra fields forbidden. | `CatalogConnectionResponse`: connection/integration/merchant/store IDs, partner and schema, enabled flag, sync timestamps and external merchant/store IDs. |
| POST | `/api/v1/integrations/{integration_id}/catalog/sync` | Required `Idempotency-Key` header (1–255 characters and not whitespace-only); no body. | `CatalogSyncResponse`: run/integration IDs, schema, status, payload hash, timestamps, received/successful/rejected/skipped/failed counts, replay link, safe error info and reused flag. |
| POST | `/api/v1/integrations/{integration_id}/catalog/ingestions/{run_id}/replay` | No body. Independently rate-limited. | `CatalogSyncResponse` for a newly reserved replay or an existing idempotent replay. |
| GET | `/api/v1/integrations/{integration_id}/catalog/products` | Optional `store_id`, `limit`, `offset`. | Paginated `CatalogProductResponse` items. |
| GET | `/api/v1/integrations/{integration_id}/catalog/ingestions` | `limit`, `offset`. | Paginated `CatalogSyncResponse` items. |
| GET | `/api/v1/integrations/{integration_id}/catalog/ingestions/{run_id}` | No body. | `CatalogIngestionDetailResponse`, including audit outcomes. |
| GET | `/api/v1/integrations/{integration_id}/catalog/quarantine` | `limit`, `offset`. | Paginated `CatalogQuarantineItem` items. |
| GET | `/api/v1/integrations/{integration_id}/catalog/health` | No body. | `CatalogHealthResponse`. |

DTO definitions are in `app/schemas/catalog_ingestion.py`:

- `CatalogConnectionRequest`: `merchant_id`, `store_id`, `partner_type`, `is_enabled`.
- `CatalogConnectionResponse`: `id`, `integration_id`, `merchant_id`, `store_id`, `partner_type`, `partner_schema_version`, `is_enabled`, `last_sync_at`, `last_successful_sync_at`, timestamps, `external_merchant_id`, `external_store_id`.
- `CatalogSyncResponse`: `id`, `integration_id`, `partner_schema_version`, `status`, `payload_hash`, timestamps, five outcome counts, `replay_of_run_id`, `error_info`, `reused`.
- Other response DTOs: `CatalogProductResponse`, `CatalogIngestionDetailResponse`, `CatalogQuarantineItem`, `CatalogHealthResponse`.

## Retry and replay

Account 2's `PartnerHttpClient` makes one request and exposes parsed `Retry-After`; Account 3 owns retry orchestration. A valid, finite, non-negative partner interval is a minimum and is never clipped to the local retry cap. Values shorter than, equal to, or longer than the cap are honoured. Invalid, non-finite, negative or absent intervals fall back to bounded local backoff and jitter.

If the partner's positive minimum cannot be waited within the remaining synchronous budget, or no synchronous attempts remain, the current run fails without sending an early retry. It records:

- `error_info.retry_deferred = true`
- `error_info.retry_not_before`: UTC ISO-8601 time
- `error_info.retry_after_seconds`: partner interval
- `error_info.error.code = partner_retry_deferred`

A fresh-fetch manual replay returns HTTP 409 until the restriction expires. Once `retry_not_before` has elapsed, manual replay is permitted. A stored snapshot can be replayed without contacting the partner. Replay creates a distinct run linked through `replay_of_run_id`; the original run and its records remain immutable. Retry counters and `integrationhub_catalog_partner_retries_total` count actual subsequent HTTP attempts, not deferred retries.

The client accepts the remaining total-time budget and applies it by phase. Connect, request-write and response-header operations retain their per-operation inactivity timeouts, initially capped by the supplied budget; these phases are not continuously constrained by the remaining monotonic deadline. A peer that trickles response-header bytes within the inactivity timeout can therefore keep header parsing alive beyond the configured budget. The client detects that overrun only after HTTPX returns from header parsing. Once response headers arrive, reads from the default HTTP/1.1 response-body network stream are capped by the then-current remaining monotonic budget, with deadline checks before and after body chunks and around JSON parsing. This is **best-effort timeout detection and body-read budgeting, not a strict wall-clock cancellation guarantee**. Custom transports may not expose the HTTPcore network stream needed to cap each socket read, and synchronous in-flight operations cannot be forcibly cancelled.

## Upsert and patch semantics

Only records supplied by the partner are applied. `CanonicalProduct.present_fields` controls patch behavior: omitted fields are preserved; explicitly supplied nulls clear nullable values; explicit empty child collections clear those collections. Omitted nested modifier `options` / Beta `choices` preserve existing options.

A product absent from a later response is not deleted, deactivated, or marked unavailable. This endpoint is upsert/patch ingestion, not an authoritative full-inventory reconciliation. Delete-by-absence requires an explicit completeness contract and is not implemented.

## Record outcomes and run status

Per-record outcomes are:

- `created`, `updated`, and `unchanged`: successful outcomes.
- `stale` and identical duplicate source rows: skipped outcomes.
- Invalid source records, conflicting duplicate identifiers, or snapshot identity/schema failures: rejected outcomes with audit details.
- Isolated persistence failures: failed outcomes with matching audit counts.

A run is `completed` when no record is rejected or failed (including a valid empty snapshot), `completed_with_errors` when record-level rejects or persistence failures occurred, and `failed` when the overall run could not complete, including a deferred partner retry or outer transaction failure. If the outer catalog transaction fails, product and outbox writes roll back; the failed run and one failed audit row per received source record are then persisted separately.

## Completion outbox

A `catalog.sync.completed` event is created only when at least one catalog record has a successful outcome (`created`, `updated`, or `unchanged`). Partially successful runs are eligible. All-rejected runs and empty snapshots do not emit an event. The outbox row, catalog state and final run status are committed in one database transaction; transaction failure rolls back both catalog and outbox changes.

## Metrics and labels

| Metric | Type | Labels |
|---|---|---|
| `integrationhub_catalog_ingestion_duration_seconds` | Histogram | `partner_type,status` |
| `integrationhub_catalog_partner_request_duration_seconds` | Histogram | `partner_type,outcome` |
| `integrationhub_catalog_partner_retries_total` | Counter | `partner_type,classification` |
| `integrationhub_catalog_ingestion_runs_total` | DB-derived gauge | `partner_type,status` |
| `integrationhub_catalog_ingestion_records_total` | DB-derived gauge | `partner_type,outcome` |
| `integrationhub_catalog_sync_retries_total` | DB-derived gauge | `partner_type` |
| `integrationhub_catalog_rejected_records_total` | DB-derived gauge | `partner_type` |
| `integrationhub_catalog_unmapped_categories_total` | DB-derived gauge | `partner_type` |
| `integrationhub_catalog_abandoned_runs_recovered_total` | DB-derived gauge | none |

Only bounded partner/status/outcome/classification values are labels. Merchant, store, integration, run and product IDs are not labels.

## Local simulators

The Account 2 simulator router mounts at the application root in development/demo mode:

- `GET /demo/partners/alpha/catalog`
- `GET /demo/partners/beta/catalog`

Simulator routes are not mounted in production; the catalog API remains under `/api/v1`.

## Abandoned processing-run limitation

The synchronous endpoint commits its idempotency reservation before partner
network I/O. This protects duplicate requests, but it also means a process
crash after reservation can leave a run with `status = 'processing'`.

The current ingestion implementation does **not** yet include an execution
lease, stale-run recovery command or automated recovery worker. The replay
endpoint intentionally accepts only terminal runs, so it cannot recover this
state. Treat an unexpectedly old processing run as an operational incident;
do not directly rewrite catalog tables, create a completion outbox event or
change the run status by hand. The separately tracked abandoned-run recovery
change must add database-backed ownership fencing, an idempotent PostgreSQL
recovery operation and crash/concurrency integration tests before this
workflow is considered operationally complete.

## Abandoned processing-run recovery

The reservation is committed before partner network I/O. Each processing run
now has a database-backed lease expiry and UUID fencing token. Live sync/replay
requests renew the lease from a separate database session; product/audit/outbox
persistence and failure finalization lock the run with the expected unexpired
token. A stale request cannot overwrite a recovery decision or commit product
side effects after losing its lease.

The operator command
`PYTHONPATH=. python scripts/recover_abandoned_catalog_runs.py --dry-run --limit 100`
previews expired runs. Remove `--dry-run` to atomically terminalize the batch
as failed, reconcile record audit rows/counts, clear leases and record
`abandoned_run_recovered`. The command does not retry the partner and does not
emit a successful completion/outbox event. Concurrent invocations use
PostgreSQL `FOR UPDATE SKIP LOCKED`; repeated runs are idempotent.

The command must be scheduled by the deployment environment's existing cron
or scheduler. Recovery is not production-operational until migration 0008 and
the application revision are deployed, the command is scheduled, and a
controlled PostgreSQL recovery drill has been performed. See
`docs/CATALOG_INGESTION_RECOVERY.md` and Section 9 of the operations runbook.
