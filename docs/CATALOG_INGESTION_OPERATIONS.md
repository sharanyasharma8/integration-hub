# Catalog ingestion operations runbook

## 1. Current operational boundary

This runbook reflects `main` commit
`5809138b84a2ae964751f12486328513cbecf6ae` (11 December 2026).

The catalog persistence schema and shared DTO contracts are implemented.
The schema includes partner configuration, canonical catalog entities,
ingestion run history and per-record outcomes. The Alpha/Beta adapter
implementation is in draft [PR #10](https://github.com/sharanyasharma8/integration-hub/pull/10).
The service/API that calls a partner, persists a complete snapshot, retries
partner failures, and replays an ingestion is not yet present on `main`.
Catalog metrics are also pending Account 3.

**Important:** the following SQL is read-only diagnostics for existing rows.
Do not treat the presence of tables as proof that a sync has been executed.
There is currently no catalog sync/replay API or scheduled ingestion command
to invoke from this main commit.

## 2. Initial checks

### Confirm the running revision and schema

Record the deployed commit before investigating data:

```bash
git rev-parse HEAD
alembic current
```

The repository's latest reviewed main CI run is
[48777963070](https://github.com/sharanyasharma8/integration-hub/actions/runs/48777963070)
for commit `5809138b84a2ae964751f12486328513cbecf6ae`. It passed the existing
Python/Java checks and applied the current Alembic schema. A deployed
environment can still differ, so verify its own revision.

### Check process, dependencies and existing metrics

| Purpose | Request | Interpretation |
|---|---|---|
| Liveness | `GET /api/v1/health/live` | Process responds; does not check dependencies |
| Readiness | `GET /api/v1/health/ready` | PostgreSQL and Redis are reachable |
| Prometheus | `GET /api/v1/metrics` | Current HTTP and webhook metrics; production requires `X-Metrics-Token` |

A ready response does not establish partner availability or catalog freshness.
Current metrics do not yet expose catalog processing measurements.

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

The current code stores `last_sync_at` and
`last_successful_sync_at`; the workflow that updates them is still pending.
A null timestamp is not evidence of a successful sync.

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

The current main branch does not yet contain the partner HTTP adapter or
catalog orchestration route, so there is no live catalog partner request path
to diagnose through this main commit. When the adapter/workflow integration
is merged, document the configured timeout, status classification, retry
budget, backoff and persisted error fields from that implementation.

For the planned failure classes, use these distinctions:

| Symptom | What it means | Safe diagnostic boundary |
|---|---|---|
| Timeout / connection failure | No usable response was obtained; partner processing may be unknown | Correlate request/run IDs and transport error category; verify bounded retry state |
| HTTP 429 | Partner rate limit | Honour the partner's valid Retry-After guidance within the configured cap |
| HTTP 5xx | Partner/server-side transient response is possible | Check retry budget, scheduled next attempt and terminal failure state |
| HTTP 401/403 | Credential or permission issue | Verify secret reference, partner account scope and rotation state; do not blindly retry |
| Malformed JSON | Response body cannot be parsed as the expected representation | Treat as a response/schema failure; retain safe error metadata, not raw body logs |
| Unsupported schema | Adapter does not support the reported schema version | Resolve adapter compatibility before reprocessing |

These are investigation categories, not a claim that the current catalog service
implements these behaviours. Account 2's one-shot HTTP adapter client and
status classifications are in draft PR #10; retry orchestration is separate
and remains pending.

Never log authorization headers, API keys, partner secrets or full raw partner
payloads.

## 7. Recovery and replay

The schema has a `replay_of_run_id` self-reference so a future workflow can
record replay lineage. It does not implement replay.

There is currently no catalog replay endpoint, CLI command, scheduler action
or automatic partner retry loop on `main`. Do not manually insert or update
catalog tables to simulate replay. Once the workflow is integrated, add its
exact authorization boundary, route/command, source snapshot selection,
retry policy and transaction semantics here.

After a real replay is available, verify:
- The new run is correctly linked to the original through
  `replay_of_run_id`.
- The run status and aggregate counters agree with record-level outcomes.
- Product rows use the same scoped external product keys and no duplicate rows
  were introduced.
- A replay of an older source snapshot has not overwritten newer product
  data.
- Metrics deltas agree with the committed run and record outcomes.

If replay fails again, preserve both run IDs and the safe error category,
stop repeated attempts until the underlying cause is corrected, and follow
the configured operator escalation policy once it exists.

### Existing webhook outbox recovery is separate

The existing outbound webhook outbox is implemented and is not a catalog
replay mechanism. PostgreSQL is the durable source of truth; Redis/RQ is the
delivery transport. The dispatcher re-enqueues due pending delivery rows and
delivery leases fence stale workers.

Useful existing commands:

```bash
docker compose logs -f api worker
alembic current
PYTHONPATH=. pytest -q tests/test_outbox_integration.py tests/test_delivery_leases.py
```

Do not use webhook retry or manual delivery-retry endpoints as a substitute
for catalog ingestion replay.

## 8. Observability and logs

### Existing Prometheus measurements

Current `GET /api/v1/metrics` includes:
- HTTP request counters and duration histogram with bounded method/route/status
  labels.
- Webhook queue depth.
- Database-derived webhook delivery counts by status.
- Webhook retry-attempt count and average delivery duration.

No catalog-specific partner request, ingestion run, record outcome,
quarantine, retry, ingestion-duration or unmapped-category metric has been
merged. Account 3 owns this metrics integration. When present, labels must
remain low-cardinality (partner type, status class, ingestion outcome);
never use product, merchant, store or run IDs or raw error messages.


**Existing exposition-format defect to fix before relying on these series:**
`app/routes/v1/metrics.py` currently appends the database-derived webhook
series using two literal backslashes before `n` at lines 38, 47 and 50. This
emits the characters `\\n` rather than actual line terminators. The custom
webhook series may therefore fail Prometheus text-format parsing. This was
identified during the Account 4 audit and is delegated to the owner of the
shared metrics integration. Add a parser-level regression test after the fix;
this Account 4 branch does not alter that shared file.

### Useful structured log fields

The existing JSON request logs include timestamps, level, logger, message and
request ID. Request completion records include method, route template, status
code and duration. Use request ID and route template for API correlation.
Worker delivery logs include safe delivery/event identifiers and status/duration
metadata.

Do not add credentials or full partner payloads to logs. Catalog snapshots and
source records can be persisted as JSONB in the database; database retention,
access controls and data minimisation must be treated separately from log
redaction.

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
| Failed partner HTTP request | Partner call did not yield a usable response | Adapter client is in draft PR #10; workflow not merged |
| Rejected individual product | One source record failed validation | DTO supports record-level errors; persistence workflow not merged |
| Partially successful catalog run | Some accepted records plus some rejected/failed records | Run status/count schema exists; writer semantics not merged |
| Fully failed ingestion | No accepted catalog result or terminal workflow failure | Status value exists; producer/transition logic not merged |
| Exhausted catalog retry | Configured partner retry budget consumed | No catalog retry orchestration on main |
| Successful replay | Reprocessing completed with expected persistent state | Replay link column exists; replay operation not merged |

A rejected product is not a failed partner HTTP request. A successful HTTP
response is not proof of a successful ingestion. A populated database schema
is not proof that a sync is running.

## 10. Release handoff checklist

Before declaring catalog operations production-ready, verify all of the
following against merged code and passing tests:

- Actual partner adapter and simulator paths, configuration and safe payload
  handling.
- Catalog ingestion API/worker entrypoint and authorization.
- Exact partner retry classification, retry timing, cap and exhaustion state.
- Run/record transaction boundaries and partial-success definition.
- Idempotent upsert, duplicate-event and stale-update behaviour.
- Manual replay process and verification queries.
- Catalog metrics names/labels and reconciliation against PostgreSQL outcomes.
- Redis interruption and worker restart tests for catalog-linked outbox events,
  if that connection is implemented.
- Data retention and access policy for JSONB source snapshots and raw records.
