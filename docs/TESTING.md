# Testing

IntegrationHub has an automated Python suite with isolated service/security tests and PostgreSQL/Redis integration tests.

## Run locally

    pip install -r requirements-dev.txt
    PYTHONPATH=. pytest -q
    PYTHONPATH=. pytest --cov=app --cov-report=term-missing
    ruff check app tests

The full GitHub Actions workflow supplies PostgreSQL 16 and Redis 7, applies the repository's Alembic migrations, exercises the immutable payload backfill path, runs the Python suite and builds both runtime images.

## Coverage boundaries

- API-key tests exercise hashing, integration ownership, authentication binding, revoked-key rejection and disabled-integration rejection using fakes.
- Webhook encryption tests exercise Fernet and AES-GCM envelopes, active/previous key rotation, webhook-bound authenticated data, malformed-envelope rejection and dual-read compatibility.
- Webhook and payload integration tests exercise PostgreSQL idempotency, retries, immutable request bytes, lease fencing, and the exact bytes signed and sent by the Python worker.
- PostgreSQL webhook-delivery tests cover both retryable 503 responses (atomic next-attempt creation) and permanent 400 responses (no automatic retry).
- Redis integration tests exercise rate-limit and queue/dispatcher dependencies in CI service containers.
- Java Maven tests exercise cross-language HMAC, AES-GCM and Fernet fixtures, PostgreSQL worker claims, retry transactions, URL safety and outbound HTTP handling.

The CI suite does not by itself prove a live Render deployment, an external receiver's behaviour, a production rollback drill, operational recovery time, or penetration-test certification. Those require a controlled staging environment and recorded execution evidence.
PR verification runs are recorded in GitHub Actions; a green run is required before merging this change.
