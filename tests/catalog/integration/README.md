# Catalog acceptance tests

This directory contains end-to-end tests for the catalog ingestion API.

The tests exercise the FastAPI application, `CatalogIngestionService`, the
Alpha/Beta adapter registry, and the real `PartnerHttpClient`. HTTP responses
are supplied through HTTPX `MockTransport`; the tests use PostgreSQL models
and the Alembic-provisioned schema. No public partner endpoint is contacted.

The acceptance suite covers:

- Alpha flat `alpha-v1` and Beta nested `beta-v2` catalog sync.
- Canonical mapping and equivalent partner payloads.
- Idempotency and duplicate handling.
- Partial updates, omitted fields, explicit nulls and empty collections.
- Invalid records, quarantine and stale source snapshots.
- Timeout, rate-limit, unavailable, and authentication responses.
- Retry exhaustion and replay.
- Merchant/store identity validation.
- Product, run, audit and outbox rollback on transaction failure.
- Health responses when no catalog sync has run.

Required application modules are imported directly, so missing dependencies
fail the tests instead of silently skipping them. The suite validates local
application and database behaviour; it does not establish live partner
connectivity, deployment, production traffic or a completed recovery drill.
