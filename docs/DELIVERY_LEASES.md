# Delivery worker lease contract

## Status

This document describes the PostgreSQL lease and fencing contract introduced before the Java worker migration. The current production path remains FastAPI + PostgreSQL outbox + Redis/RQ + the Python delivery worker. This change does not enable a Java worker or change the queue transport.

## Why the lease is needed

A delivery attempt can outlive a worker process or its configured processing window. A replacement worker must be able to recover the pending row, but the original worker must not be allowed to overwrite the replacement worker's result or create a second retry chain after it has lost ownership.

A timestamp alone cannot provide that guarantee. Each successful claim therefore receives a fresh random UUID `lease_token` and an expiry timestamp.

## State and ownership rules

For one `webhook_deliveries` row:

1. A due `pending` row with no active lease is eligible to be claimed.
2. Claim is a single conditional PostgreSQL UPDATE. It sets `processing_started_at`, `lease_token` and `lease_expires_at`, then commits before network I/O.
3. The worker performs destination validation, secret decryption, signing and HTTP delivery outside the claim transaction.
4. A result update must match both the delivery ID and the worker's current `lease_token`.
5. Result persistence clears `processing_started_at`, `lease_token` and `lease_expires_at`.
6. A retryable failure updates the prior attempt and inserts the next attempt in the same database transaction. The insert happens only when the lease-token-guarded update succeeds.
7. When a lease expires, another worker may claim the row with a new token. The old token is then fenced out.

The token comparison is the ownership check. Expiry makes a row eligible for takeover; replacing the token prevents the former owner from writing after takeover. Completion does not depend solely on wall-clock expiry, which avoids discarding a result when no replacement has actually claimed the row.

## Timing constraints

`WEBHOOK_PROCESSING_LEASE_SECONDS` defaults to 300 seconds and has a minimum of 120 seconds. `WEBHOOK_DELIVERY_TIMEOUT_SECONDS` is capped at 60 seconds. Keep the lease longer than the outbound timeout plus expected local processing and database-persistence overhead. There is no lease heartbeat in this version; a future worker that supports long-running delivery must implement renewal with the same token before increasing its execution window.

## Compatibility with existing rows

Migration `0003_delivery_worker_leases` adds nullable lease columns without rewriting existing delivery history. Rows claimed by the previous timestamp-only worker remain protected by `processing_started_at` until that legacy lease window elapses. New claims write both the timestamp and the fencing token.

The outbox dispatcher clears and republishes a stale queue marker only when the legacy timestamp is stale or an explicit token lease has expired. A valid current lease is not cleared merely because the queue-enqueue timestamp is old.

## Concurrency and delivery semantics

- Concurrent claims use one conditional UPDATE; PostgreSQL rechecks the predicate after row-lock waits, so only one worker receives the active token.
- A stale worker cannot mark success, mark failure or create a retry attempt after another worker has taken ownership.
- The claim transaction commits before outbound HTTP. No database transaction is held open while waiting for a receiver.
- Delivery remains **at least once**. The worker can still lose its process after a receiver accepts an event but before the result is persisted. Receivers must deduplicate using the stable `event_id`; the per-attempt delivery ID changes on retry.
- A lease is not a distributed exactly-once mechanism and does not guarantee that two sends can never overlap after an external call exceeds the lease duration. The current timeout/lease bounds reduce that risk; receiver idempotency remains mandatory.

## Contract for the future Java worker

The Java service must implement the same persistence contract:

- Claim only rows with `status = 'pending'` and no active lease, additionally respecting `next_retry_at`.
- Generate a new unpredictable UUID lease token for each successful claim.
- Persist the token and lease expiry atomically before starting HTTP delivery.
- Commit success/failure/retry state only with a conditional update matching delivery ID, pending status and exact lease token.
- Clear the lease fields as part of the same transaction that records a terminal or failed attempt.
- Insert a next retry row only after the guarded failure update succeeds, in that same transaction.
- Never hold a PostgreSQL transaction open across HTTP delivery.
- Preserve `event_id` across retries and report at-least-once semantics.

Alembic remains the only schema-migration owner. Java should use explicit SQL/JDBC against the established schema and must not run automatic schema generation.

## Verification

The PostgreSQL integration tests in `tests/test_delivery_leases.py` cover simultaneous claims, ownership-token enforcement, expired-lease takeover, legacy timestamp compatibility and prevention of stale retry creation. CI runs these tests against its PostgreSQL service.
