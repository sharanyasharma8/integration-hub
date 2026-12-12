# Catalog ingestion operations runbook

## 1. Current operational boundary

The latest code-bearing main revision with full CI validation is
`c8cfc86ea3f2aa0c7c334a917b7bcfbb0a4dc205`. It includes migrations
0006/0007/0008, canonical catalog entities, Alpha/Beta adapters, partner
timeout follow-up, authenticated catalog connection/sync/replay/query routes,
PostgreSQL record auditing, retry/Retry-After handling, transactional outbox,
catalog metrics and lease-backed abandoned-run recovery.

PR #13 merged as 3d474eae4ae0a6de8b53382e7cf3739584ceeaa7; exact-head CI
run 48825207876 passed. PR #12 merged as
39868350158d1eb650e63e03ac2c0725edf20276; exact retargeted candidate CI
run 48825886331 passed 254 Python tests, 82% coverage, Ruff, PostgreSQL and
Docker checks, 20 Java tests and the Java runtime image build.

PR #9 is merged. Its exact final CI run 48826983781 passed 303 Python tests,
86% coverage, zero skips and 20 Java tests; Ruff, PostgreSQL, Docker and both
workflow jobs passed.

The code being merged is not proof of deployment. Before using these endpoints,
record the deployed commit, verify Alembic is at head and confirm the target
environment's partner settings. Alpha/Beta endpoints are deterministic
simulators; no live merchant provider connectivity or production deployment is
claimed.

**Recovery is merged into main but must be deployed before operational use.**
Migration 0008 adds a database-backed lease and fencing token to processing
runs. The existing RQ worker runs the bounded recovery
loop immediately at startup and every 60 seconds by default; it needs no
additional service or scheduler dependency. The operator CLI is described in
Section 11 and `docs/CATALOG_INGESTION_RECOVERY.md`. Recovery only terminalizes
runs whose lease is expired according to PostgreSQL time. It never
automatically retries a partner request or emits a successful completion event.

Do not manually change run status, lease tokens or manufacture completion/
outbox data in SQL. Use the controlled recovery command after migration 0008
and the corresponding application revision are deployed.

The SQL in this document is read-only unless explicitly labelled. Never write
directly to catalog tables to repair an ingestion result. Use the authenticated
API after the integrated routes are deployed.

## 2. Initial checks

### Confirm the running revision and schema

Record the deployed commit before investigating data:

```bash
git rev-parse HEAD
alembic current
```

The pre-catalog main baseline commit c87bac887126ca00306c257a31c06d4565639bf1
passed CI run 48794032806 (171 Python tests, 79% coverage and 20 Java tests).
The merged catalog ingestion candidate passed exact-head CI run 48825886331
(254 Python tests, 82% coverage and 20 Java tests), including Ruff,
PostgreSQL migration/integration and Docker checks. A deployed environment can
still differ, so verify its own revision.

### Check process, dependencies and existing metrics

| Purpose | Request | Interpretation |
|---|---|---|
| Liveness | `GET /api/v1/health/live` | Process responds; does not check dependencies |
| Readiness | `GET /api/v1/health/ready` | PostgreSQL and Redis are reachable |
| Prometheus | `GET /api/v1/metrics` | HTTP, webhook and catalog metrics; production requires `X-Metrics-Token` |

A ready response does not establish partner availability or catalog freshness.
Current main metrics expose HTTP, webhook and catalog measurements. The
catalog series listed in Section 8 are part of the merged ingestion service.

## 3. Integration and partner configuration

The configured partner/store relationship is stored in
`catalog_connections`. Use the Integration ID to inspect the current
configuration. The following names match the current SQLAlchemy models:

```sql
SELECT
    i.id AS integration_id,
    i.name AS integration_name,
    c.partner_type,
    c.partner_schema_version,
    c.is_enabled,
    c.last_sync_at,
    c.last_successful_sync_at,
    m.id AS merchant_id,
    m.external_merchant_id,
    m.name AS merchant_name,
    s.id AS store_id,
    s.external_store_id,
    s.name AS store_name,
    s.currency_code
FROM catalog_connections AS c
JOIN integrations AS i ON i.id = c.integration_id
JOIN merchants AS m ON m.id = c.merchant_id
JOIN stores AS s
  ON s.id = c.store_id
 AND s.merchant_id = c.merchant_id
WHERE c.integration_id = :integration_id;
```

The composite Store/Merchant foreign key prevents a connection from referring
to a store owned by a different merchant. If this query returns no row, check
that the Integration and catalog connection were actually configured. Do not
infer a partner type from an integration name.

The merged catalog ingestion service updates `last_sync_at` for completed/failed
attempts and updates `last_successful_sync_at` only when at least one record
has a successful outcome (`created`, `updated` or `unchanged`). A null
successful timestamp therefore means no ingestion has yet produced a
successful record outcome.

## 4. Inspect ingestion history and record outcomes

### Most recent runs

```sql
SELECT
    id,
    integration_id,
    request_idempotency_key,
    partner_schema_version,
    status,
    started_at,
    completed_at,
    received_record_count,
    successful_record_count,
    rejected_record_count,
    skipped_record_count,
    failed_record_count,
    replay_of_run_id,
    error_info
FROM catalog_ingestion_runs
WHERE integration_id = :integration_id
ORDER BY started_at DESC
LIMIT 20;
```

The database constrains the run status to
`pending`, `processing`, `completed`,
`completed_with_errors`, `failed` and `cancelled`.
These are available persisted values, not proof that a workflow currently
creates or transitions them.

### Rejected and failed source records

```sql
SELECT
    r.id,
    r.run_id,
    r.record_index,
    r.external_product_id,
    r.outcome_status,
    r.validation_errors,
    r.created_at
FROM catalog_ingestion_records AS r
JOIN catalog_ingestion_runs AS run ON run.id = r.run_id
WHERE run.integration_id = :integration_id
  AND r.outcome_status IN ('rejected', 'failed')
ORDER BY r.created_at DESC
LIMIT 100;
```

Use the record index and external product identifier to correlate a rejected
source item. The `validation_errors` JSONB column holds the structured
diagnostics supplied by the ingestion workflow. Review messages before
sharing externally.

### Unmapped categories

```sql
SELECT
    c.id,
    c.external_category_id,
    c.name,
    c.canonical_category_key,
    count(p.id) AS product_count
FROM catalog_categories AS c
LEFT JOIN catalog_products AS p ON p.category_id = c.id
WHERE c.integration_id = :integration_id
  AND c.is_mapped = false
GROUP BY c.id, c.external_category_id, c.name, c.canonical_category_key
ORDER BY product_count DESC, c.name;
```

An unmapped category is represented explicitly. The schema requires a
canonical key whenever `is_mapped = true`. Category mapping policy and
operator mutation endpoint are not yet provided by the catalog workflow.

### Inspect catalog records without exposing stored raw payloads

```sql
SELECT
    id,
    external_product_id,
    name,
    price_amount,
    currency_code,
    availability_status,
    category_id,
    source_updated_at,
    last_ingested_at,
    content_hash
FROM catalog_products
WHERE integration_id = :integration_id
ORDER BY updated_at DESC
LIMIT 100;
```

Variants, modifier groups and options are children of a product. For focused
inspection, query `product_variants`, `modifier_groups` and
`modifier_options` by their parent IDs. Do not select raw snapshot/record
JSON unless you have a documented need and appropriate database access.

## 5. Data-quality investigation

Use this sequence when run history becomes populated:

1. Identify the relevant run and its partner schema version.
2. Compare run aggregate counts with the per-record outcomes.
3. Inspect `rejected` and `failed` records and their structured validation
   errors.
4. For category issues, distinguish an unmapped category from an invalid
   product. An unmapped category is represented by
   `catalog_categories.is_mapped = false`.
5. For a stale update, inspect the record outcome and compare the source
   timestamp to the product's persisted `source_updated_at`.
6. For apparent duplicates, use the scoped unique key query below. The database
   uniqueness constraint should prevent duplicate Product rows under the same
   Integration and external product ID.

```sql
SELECT integration_id, external_product_id, count(*) AS row_count
FROM catalog_products
WHERE integration_id = :integration_id
GROUP BY integration_id, external_product_id
HAVING count(*) > 1;
```

A product uniqueness constraint does not prove the ingestion workflow handles
a uniqueness conflict safely. That upsert and retry behaviour still needs
end-to-end tests.

## 6. Partner failure investigation

The following API and classifications describe the catalog-ingestion
implementation merged into `main`. They are present in the repository, but a
target environment can use them only after the matching application revision
and Alembic migrations are deployed.

### Trigger and inspect

Configure the connection with the owner-authenticated request:

```http
PUT /api/v1/integrations/{integration_id}/catalog-connection
Content-Type: application/json
```

```json
{
  "merchant_id": "internal-merchant-uuid",
  "store_id": "internal-store-uuid",
  "partner_type": "alpha",
  "is_enabled": true
}
```

Then trigger a bounded synchronous fetch:

```http
POST /api/v1/integrations/{integration_id}/catalog/sync
Idempotency-Key: unique-business-request-key
```

There is no request body and no caller-supplied partner URL or credential.
The caller must be an authenticated owner of the Integration. The response
contains `id` (run ID), `status`, `payload_hash`, record counts,
`error_info` and `reused`. Use:
- `GET /api/v1/integrations/{integration_id}/catalog/ingestions` for recent
  runs.
- `GET /api/v1/integrations/{integration_id}/catalog/ingestions/{run_id}`
  for run detail and record outcomes.
- `GET /api/v1/integrations/{integration_id}/catalog/quarantine` for
  rejected/failed record errors (raw records are not returned).
- `GET /api/v1/integrations/{integration_id}/catalog/products` to verify
  current canonical rows.
- `GET /api/v1/integrations/{integration_id}/catalog/health` for connection
  state and aggregate counts.

**No-run status:** the current PR #12 expression
`service.repo.list_runs(...)[0]` selects the returned `items` list. Its
subsequent truthiness check returns `last_run_status=None` when the list is
empty. The dedicated Account 4 health regression is included in the integrated
PR #9 exact-head CI run 48826983781 passed the no-run health regression.

### Retry defaults and classifications

PR #12 defaults:
- Partner-fetch time budget: 30 seconds (best-effort; not a hard wall-clock cancellation guarantee).
- Maximum partner attempts: 3 total (initial request plus at most two retries).
- Base backoff: 0.25 seconds.
- Maximum exponential-backoff delay: 3 seconds. A valid partner
  Retry-After is a separate minimum and is not clipped to this value.
- Connect/read/write/pool timeouts: 3/10/5/3 seconds.
- Maximum partner response body: 1 MiB.

| Partner condition | Run error code | Retry? | Operator action |
|---|---|---|---|
| Timeout/connect/read/write/pool error | `partner_transient_failure` or `catalog_sync_timeout` | Yes, within 3 attempts/deadline | Check network/TLS/partner availability; inspect `error_info.retry_count`; replay after endpoint restoration if no snapshot was saved |
| HTTP 408/425/5xx | `partner_transient_failure` | Yes | Check partner status and retry count; do not send unbounded repeats |
| HTTP 429 | `partner_rate_limited` or `partner_retry_deferred` | Yes when the required delay fits the remaining fetch budget; otherwise deferred | Never retry before Retry-After; wait until recorded `retry_not_before` before manual replay |
| HTTP 401 | `partner_authentication_failure` | No | Correct credentials out of band, then replay |
| HTTP 403 | `partner_authorization_failure` | No | Correct account/store permissions before replay |
| Other non-success 4xx | `partner_http_error` | No | Inspect partner request contract and account scope; do not retry blindly |
| Invalid JSON/content type/body over 1 MiB | `partner_malformed_response` | No | Inspect partner response schema/transport; raw bodies are not application-log output |
| Unsupported schema version | `unsupported_partner_schema` | No | Deploy compatible adapter/schema support before replay |
| Merchant/store/partner/schema identity mismatch | `merchant_identity_mismatch`, `store_identity_mismatch`, `partner_type_mismatch`, `partner_schema_version_mismatch` | No | Verify CatalogConnection and partner envelope; do not bypass identity validation |

### Correlation and cause

Capture these values before any recovery action:
- `integration_id` and `run_id` from the API.
- Caller-supplied `Idempotency-Key` (do not reuse it for another logical sync).
- `partner_type`, `partner_schema_version`, `payload_hash`.
- Run `status`, `error_info.error.code`, safe message and `retry_count`.
- For record errors: `record_index`, `external_product_id`,
  `outcome_status` and structured `validation_errors`.
- For completion webhooks: the `catalog.sync.completed` payload's
  `run_id`, plus WebhookDelivery ID and event ID.

Use run detail and SQL in Sections 4/5 to establish whether the failure
happened before snapshot receipt, during per-record validation, during the
database transaction or after the catalog/outbox transaction. Do not include
raw catalog JSON, auth headers or partner secrets in incident tickets.

## 7. Recovery and replay

PR #12's replay route is:

```http
POST /api/v1/integrations/{integration_id}/catalog/ingestions/{run_id}/replay
```

It is owner-authenticated and accepts no request body. It creates a new run
with `replay_of_run_id` pointing to the original and reserves the stable key
`replay-{original_run_id}`. A repeated replay returns the existing replay
run with `reused=true`.

Source selection:
- If the original run contains a non-empty `raw_catalog_snapshot`, replay
  re-normalizes and applies that stored source envelope.
- If the original has no snapshot (for example a transport failure before
  response receipt), replay makes a new bounded partner request using the
  currently configured endpoint.

Replay is appropriate only after correcting the underlying cause and waiting
until any recorded `retry_not_before` time. Correct
credentials/configuration or partner availability first; then replay the
original run. Do not replay a run in `processing` or before the partner's
Retry-After restriction expires. When replaying a stored
older source snapshot, source timestamp rules prevent it overwriting a newer
product; older records are marked `stale` and equal-timestamp conflicting
records are rejected.

### Verify recovery

1. Capture original and replay run IDs.
2. Confirm replay detail has `replay_of_run_id` equal to the original ID.
3. Confirm replay status and successful/rejected/skipped/failed counts.
4. Query products by `integration_id` and `external_product_id`; confirm
   one row per canonical identity.
5. Compare replay per-record audit rows to aggregate counters.
6. Compare database-derived metrics with persisted runs, outcomes and retry
   counts.
7. Confirm a `catalog.sync.completed` notification intent references the
   terminal run, not a rolled-back transaction.

### Limitations requiring operator awareness

The sync endpoint remains synchronous, and its durable reservation can leave
a `processing` run when a process terminates before finalization. The recovery
implementation merged in PR #15 adds lease-based recovery in the existing RQ
worker: it sweeps expired leases at startup and every 60 seconds by default.
The feature is present in `main`, but it is not available in a target
environment until migration 0008 and the matching worker revision are deployed.
Before that rollout, preserve the run ID and do not assume an old processing
run will self-recover.

The transaction-failure audit/counter regression passed in the current
integrated Account 3 CI. Account 4's no-run health regression, real Alpha/Beta end-to-end tests,
transaction rollback and Prometheus parser/database reconciliation passed in
exact-head PR #9 CI run 48826983781. PR #15's recovery tests passed in exact-head
CI run 48969093285. The follow-up gauge exposition correction and parser-level
regression passed on main in CI run 48972781170. The latest code-bearing main
CI run [48977052423](https://github.com/sharanyasharma8/integration-hub/actions/runs/48977052423)
passed 315 Python tests at 86% coverage, Ruff, PostgreSQL migration/backfill
checks, Docker, and 20 Java tests plus the runtime image. The latest main-head
CI run [48977510389](https://github.com/sharanyasharma8/integration-hub/actions/runs/48977510389)
also passed both jobs after the final documentation-only commits. CI is not
production operational acceptance.



## 8. Observability and logs

### Catalog Prometheus measurements (merged into main)

| Metric | Type | Labels / source |
|---|---|---|
| `integrationhub_catalog_ingestion_duration_seconds` | Histogram | `partner_type,status` |
| `integrationhub_catalog_partner_request_duration_seconds` | Histogram | `partner_type,outcome` |
| `integrationhub_catalog_partner_retries_total` | Counter | `partner_type,classification` |
| `integrationhub_catalog_ingestion_runs_total` | DB-derived gauge | `partner_type,status` |
| `integrationhub_catalog_ingestion_records_total` | DB-derived gauge | `partner_type,outcome` |
| `integrationhub_catalog_sync_retries_total` | DB-derived gauge | `partner_type` |
| `integrationhub_catalog_rejected_records_total` | DB-derived gauge | `partner_type` |
| `integrationhub_catalog_unmapped_categories_total` | DB-derived gauge | `partner_type` |

The DB-derived gauges query PostgreSQL at scrape time. Partner request/run
duration histograms and the retry counter are process-local Prometheus
instruments. Labels must remain bounded; never use integration, merchant,
store, product, run or delivery IDs or raw error messages.

Existing webhook measurements remain:
- `integrationhub_webhook_deliveries_by_status{status}`
- `integrationhub_webhook_retry_attempts_total`
- `integrationhub_webhook_delivery_duration_average_milliseconds`

PR #12 corrects the custom database-derived metric line endings to actual
newline characters. The Account 4 parser regression is in
`tests/catalog/operations/test_catalog_metrics_acceptance.py`; it scrapes
`/api/v1/metrics`, parses with
`prometheus_client.parser.text_string_to_metric_families` and reconciles
series with PostgreSQL. The parser/reconciliation test is merged with the Account 4 acceptance layer
and passed exact-head PR #9 CI run 48826983781. PR #15 adds the recovered-run
gauge; its Prometheus exposition, HELP/TYPE metadata and PostgreSQL
reconciliation are covered by the post-merge parser regression in main CI
run 48977052423.

### Useful structured log fields

Use request ID and route template to correlate API calls. Use the run ID,
integration ID, partner type, payload hash and safe error code for catalog
incidents. Use record index/external product ID for individual outcomes. Use
WebhookDelivery ID/event ID for outbound notification correlation. Do not add
credentials, tokens or full partner snapshots to logs.

### Existing webhook delivery SQL

The following query inspects the outbound webhook path, not catalog runs:

```sql
SELECT
    id,
    event_id,
    webhook_id,
    event_type,
    status,
    attempt_number,
    response_status_code,
    error_message,
    duration_ms,
    created_at,
    next_retry_at,
    queue_enqueued_at,
    lease_expires_at
FROM webhook_deliveries
WHERE created_at >= now() - interval '24 hours'
ORDER BY created_at DESC
LIMIT 100;
```

Review `error_message` before sharing it externally. Avoid selecting payload
bytes or secrets in routine investigations.



## 9. Failure boundaries

| Boundary | Meaning | Current evidence |
|---|---|---|
| Failed partner HTTP request | Partner call did not yield a usable response | Failed-run classification and replay behaviour passed the integrated PR #9 CI |
| Rejected individual product | One source record failed validation | Per-record audit rows and quarantine response passed PostgreSQL/API acceptance |
| Partially successful catalog run | Some accepted records plus rejected/failed records | `completed_with_errors` and partial-success outcomes passed the integrated acceptance suite |
| Fully failed ingestion | Transport, configuration, envelope or identity failure | `failed` run and absence of catalog writes passed the integrated acceptance suite |
| Exhausted catalog retry | Configured partner retry budget consumed | Three attempts maximum; exhaustion/replay recovery covered by CI |
| Successful replay | Reprocessing completed with expected persistent state | New replay run links through `replay_of_run_id`; production recovery drill not performed |

A rejected product is not a failed partner HTTP request. A successful HTTP
response is not proof of a successful ingestion. A populated database schema
is not proof that a sync is running. The ingestion implementation, Account 4
acceptance layer and PR #15 abandoned-run recovery are merged. No production
availability is implied until migration 0008, the matching API/RQ worker
revision and a controlled recovery drill are complete.

## 10. Release handoff checklist

Before declaring catalog operations production-ready, verify all of the
following against the intended release revision and passing tests:

- Actual partner adapter and simulator paths, configuration and safe payload
  handling.
- Catalog ingestion API, operator recovery command and authorization boundaries.
- Exact partner retry classification, retry timing, cap and exhaustion state.
- Run/record transaction boundaries and partial-success definition.
- Idempotent upsert, duplicate-event and stale-update behaviour.
- Manual replay process and verification queries.
- Catalog metrics names/labels and reconciliation against PostgreSQL outcomes.
- Redis interruption and worker restart tests for catalog-linked outbox events,
  if that connection is implemented.
- Data retention and access policy for JSONB source snapshots and raw records.

## 11. Abandoned processing-run recovery

### Understand the lease

A newly reserved processing run receives a UUID fencing token and a database
expiry. The live sync/replay request renews the lease on a separate database
session while partner I/O and snapshot processing are active. The default TTL
is 300 seconds and configuration validation requires it to exceed the maximum
configured partner-fetch budget by at least 30 seconds.

The final product/audit/outbox transaction locks the run using its exact token
before writing and clears the token in the same transaction as the terminal
status. A request that resumes after a recovery decision cannot write products
or overwrite the recovered run.

### Preview candidates

Run this from the deployed application revision with its normal database
environment:

```bash
PYTHONPATH=. python scripts/recover_abandoned_catalog_runs.py --dry-run --limit 100
```

Review the emitted run IDs, integration IDs, partner types and lease expiries.
The command is read-only in dry-run mode.

### Recover an approved batch

```bash
PYTHONPATH=. python scripts/recover_abandoned_catalog_runs.py --limit 100
```

The operation selects expired processing rows using PostgreSQL row locks with
`SKIP LOCKED`. It atomically marks runs failed with
`abandoned_run_recovered`, reconciles per-record audit outcomes and counts,
clears the lease, and preserves the actual retry count. Missing durable audit
rows are represented by failed placeholders without invented partner payloads
or product IDs. No partner request is issued and no success outbox event is
created. Repeated invocation is safe.

The metrics endpoint exposes
`integrationhub_catalog_abandoned_runs_recovered_total`. The command returns
the exact run identifiers in JSON for incident tracking.

### Automatic worker loop and rollout

The existing RQ worker starts the catalog recovery loop alongside the
outbox dispatcher. It runs a sweep immediately when the worker starts and
then every `CATALOG_SYNC_RECOVERY_INTERVAL_SECONDS` (default 60 seconds),
processing at most `CATALOG_SYNC_RECOVERY_BATCH_SIZE` (default 100) runs.
Multiple worker replicas are safe because the PostgreSQL recovery operation
uses `FOR UPDATE SKIP LOCKED`. A transient database error is logged and the
next pass retries automatically. Each successful pass logs
`Catalog abandoned-run recovery sweep completed`, including a recovered
count; a zero count is still evidence that the database sweep succeeded.

### Migration 0008 cutover

Migration 0008's check constraint is intentionally strict: processing rows
must have a lease token and expiry, and terminal rows must have both cleared.
Pre-0008 API writers do neither. Therefore the migration must not run while
an old API instance can process catalog sync/replay writes.

1. Pause new catalog sync/replay traffic and drain in-flight requests.
2. Stop all pre-0008 API instances (or otherwise ensure they cannot resume
   catalog writes) before running the migration.
3. Record remaining `processing` rows with read-only queries; do not change
   them manually. Migration 0008 gives those rows a five-minute grace lease.
4. Run `alembic upgrade head`, then deploy/restart every API instance and the
   RQ worker from the same release.
5. Verify `alembic current` reports `0008_catalog_ingest_lease` and worker
   logs show the successful sweep message. The checked-in Render Blueprint
   runs Alembic in `preDeployCommand`; coordinate the maintenance window
   because that command alone does not stop older API writers.
6. In staging, complete the expired-run drill described in
   `docs/CATALOG_INGESTION_RECOVERY.md`; reopen catalog sync/replay only after
   the API and worker are on the new release.

Do not call this production-operational until all of the following are true:
1. Alembic reports migration 0008 as current.
2. The matching API and RQ worker revisions are deployed.
3. The RQ worker is running and the periodic recovery loop is confirmed in logs.
4. A controlled expired-run recovery drill has been completed against
   PostgreSQL, including confirming that no completion event is emitted.

