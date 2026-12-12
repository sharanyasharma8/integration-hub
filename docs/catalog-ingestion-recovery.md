# Catalog abandoned-run recovery

## Problem and scope

Catalog sync reserves the caller's idempotency key in PostgreSQL before it
contacts the configured partner. This closes the duplicate-request window, but
a process crash between reservation and finalization can leave a run in
`processing` indefinitely. The normal replay endpoint accepts terminal runs
only and is not a recovery operation.

This change adds a database-backed execution lease, a fencing token, an
idempotent PostgreSQL recovery operation and a controlled operator command.
Recovery marks the abandoned attempt failed; it does not retry the partner
request, replay a stored snapshot, write product state, or emit a successful
completion event.

## Lease and ownership contract

Each newly reserved processing run receives:

- `lease_token`: a fresh UUID fencing token.
- `lease_expires_at`: PostgreSQL's current time plus the configured lease TTL.

The default `CATALOG_SYNC_LEASE_TTL_SECONDS` is 300 seconds. Configuration
validation requires the lease TTL to exceed
`CATALOG_SYNC_OVERALL_TIMEOUT_SECONDS` by at least 30 seconds. The fetch
budget itself is capped at 180 seconds by the existing configuration.

A live request renews its lease from a separate SQLAlchemy session every
30 seconds (or less for shorter configured leases). Renewal succeeds only
when the row is still `processing`, the token still matches and the old lease
has not expired. A transient heartbeat database error is logged and retried;
the request's final database writes independently verify ownership and expiry.

The snapshot persistence transaction locks the run row with the expected
token before it touches products, audit records or the completion outbox. It
clears the lease in the same transaction that changes the run to
`completed` or `completed_with_errors`. Failed finalization similarly locks
and fences the row before writing terminal failure information. A late original
request whose token has been cleared/replaced returns the current run state
instead of overwriting recovery.

## Recovery transaction

The recovery service selects only rows where:

- `status = 'processing'`;
- a lease token and expiry are present; and
- `lease_expires_at <= now()` according to the database clock.

Rows are ordered by expiry and claimed with
`SELECT ... FOR UPDATE SKIP LOCKED`. Concurrent recovery processes therefore
claim disjoint rows. The row transition, audit reconciliation, aggregate
counts, terminal timestamp and lease clearing are committed in one database
transaction. Repeated execution is naturally idempotent because recovered runs
are terminal and have no lease.

Each recovered run gets:

- status `failed` and error code `abandoned_run_recovered`;
- the original retry count preserved, not incremented;
- recovery classification, recovered time, expired lease time, original start
  time and `partner_retry_issued: false` in `error_info.recovery`;
- record audit rows reconciled to exact aggregate counts.

Existing incomplete audit rows become `failed` with a recovery validation
error. If the durable received count exceeds the available audit rows,
placeholder failed audit rows are created with an explicit
`abandoned_run_record_unavailable` classification and no invented product ID
or source payload. Existing completed audit outcomes are preserved.

Recovery does not update `last_successful_sync_at`, does not increment retry
metrics and does not create a `catalog.sync.completed` webhook/outbox event.
A database error rolls back the whole recovery batch.

## Operator entry point

First inspect eligible rows without modifying them:

```bash
PYTHONPATH=. python scripts/recover_abandoned_catalog_runs.py --dry-run --limit 100
```

Recover an approved batch:

```bash
PYTHONPATH=. python scripts/recover_abandoned_catalog_runs.py --limit 100
```

The command prints the affected run IDs, integration IDs, partner types,
expired lease times and recovery classification as JSON. It exits non-zero if
the transaction fails. The command is safe to invoke repeatedly and supports
limits from 1 through 1000.

The existing RQ worker now hosts the periodic recovery loop; no
additional scheduler package, cron process or paid Render service is required.
It performs one bounded sweep at worker startup, then repeats every
`CATALOG_SYNC_RECOVERY_INTERVAL_SECONDS` (default 60 seconds), processing up
to `CATALOG_SYNC_RECOVERY_BATCH_SIZE` (default 100) runs per pass. All worker
replicas may execute the loop; PostgreSQL `FOR UPDATE SKIP LOCKED` ensures
they claim disjoint runs. A transient database failure is logged and retried
on the next interval without terminating the webhook worker.

The CLI remains available for a dry-run preview, an operator-triggered batch,
or an incident where a one-off recovery is needed. Use dry-run mode before a
manual recovery batch during rollout.

## Metrics and visibility

The metrics endpoint exposes the database-derived gauge
`integrationhub_catalog_abandoned_runs_recovered_total`. Operators can also
inspect catalog run history and per-record audit through the existing
authenticated APIs. The recovery result itself includes run and integration
identifiers for log aggregation or incident tickets.

## Failure and concurrency guarantees

PostgreSQL integration tests cover unexpired and expired leases, heartbeat
renewal, stale-token fencing after recovery, two recovery attempts competing
for a locked run, two concurrent workers claiming distinct runs, repeated
recovery, partial audit reconciliation, idempotency reuse, absence of a false
completion delivery, dry-run behaviour and transaction rollback.

The synchronous partner timeout remains best-effort. A slow or trickling
response-header phase can exceed the nominal budget before the client detects
the overrun. The heartbeat protects a live process during that phase; if the
process or database connection genuinely dies and renewal stops, the lease
eventually expires and the recovery operation can safely terminalize the run.

## Deployment boundary

The migration is additive (revision `0008_catalog_ingest_lease`) and grants
pre-existing processing rows a five-minute grace lease. Its check constraint
then requires every `processing` row to have both lease columns, and every
terminal row to have both cleared.

### Required mixed-version cutover

Do **not** apply migration 0008 while a pre-0008 API instance can still accept
catalog sync/replay requests. Old writers do not populate lease fields when
reserving a run and do not clear them when finalizing one; after the check
constraint is installed, those writes can fail. The five-minute grace lease
protects rows that were already processing at migration time; it does not make
mixed-version API writers compatible.

Use a coordinated maintenance window:

1. Pause new catalog sync and replay traffic at the gateway or application
   maintenance boundary. Drain in-flight catalog requests and stop every
   pre-0008 API instance so none can resume catalog writes during migration.
2. Before the migration, capture a read-only count/list of remaining
   `processing` runs. Do not manually alter their status or lease data.
3. Apply `alembic upgrade head` (the checked-in Render Blueprint invokes this
   through its pre-deploy command) while old API writers remain stopped.
4. Deploy/restart all API instances and the existing RQ worker from the same
   release containing migration 0008. Confirm `alembic current` reports
   `0008_catalog_ingest_lease`.
5. Confirm worker logs contain
   `Catalog abandoned-run recovery sweep completed` after startup and at
   the configured interval. The message is emitted even when zero runs were
   recovered.
6. In staging, perform a controlled drill with an expired processing run.
   Verify it becomes failed with `abandoned_run_recovered`, audit counts
   reconcile, the stale token cannot write, and no completion outbox row is
   emitted. Only then reopen catalog sync/replay traffic.

For platforms that run migrations in a pre-deploy phase while the previous API
revision is still serving, explicitly pause/drain catalog sync/replay and stop
the old API writers before triggering that phase. A pre-deploy migration
command by itself is not a mixed-version compatibility mechanism.

This implementation is not production-operational until migration 0008 is
applied, the matching API and RQ worker revisions are deployed, the periodic
loop is verified from worker logs, and a controlled recovery drill is
completed against PostgreSQL. CI proves code and database integration tests,
not production deployment or a manual recovery drill.
