# Testing

IntegrationHub has a small pytest suite for the API-key and webhook control paths. The suite is designed to run offline; it does not need a local PostgreSQL server, Redis instance, real webhook receiver, or third-party credentials.

## Run the suite

Use Python 3.12, create and activate a virtual environment, then install the development dependencies:

    python -m venv .venv
    source .venv/bin/activate
    python -m pip install -r requirements-dev.txt
    pytest -q

On Windows PowerShell, activate the environment with:

    .venv\Scripts\Activate.ps1

The same pytest command is used in the repository's GitHub Actions workflow.

## What is covered

- API-key creation verifies that only the SHA-256 digest is passed to persistence, while the raw key is returned separately, and that creation first checks integration ownership.
- API-key authentication verifies that each valid key resolves to the integration attached to its stored hash, that unknown or modified keys fail, and that revoked keys are rejected without updating last-used metadata.
- Disabled integrations cannot authenticate even when the attached API-key record is active.
- HMAC tests verify a valid signature and reject both a changed payload and a changed signature.
- Webhook success verifies the outbound event, delivery identifier and signature headers, and the persisted success status, response code, response snippet and delivery timestamp.
- Webhook failure verifies the failed status, captured response details, configured backoff delay, and delayed retry scheduling.
- Retry-history coverage verifies that an automatic retry has a new delivery identifier and incremented attempt number while the prior failed row remains present and failed.
- Retry-limit coverage verifies that the configured final attempt becomes exhausted without scheduling another job.
- Event triggering verifies that pending delivery records are created and jobs are enqueued rather than performing HTTP delivery inline.

## Fakes and mocks

The tests replace API-key, integration, webhook and delivery repositories with small in-memory fakes. The worker's database session factory is replaced with a closable fake session. Outbound HTTP is replaced at the httpx.post boundary with deterministic responses, and queue access is replaced with an in-memory recorder for immediate and delayed enqueue calls.

The HMAC signing and verification functions themselves are exercised; no external signing service is involved.

## Scope and limitations

These tests exercise service and worker logic with fake persistence. They do not validate PostgreSQL schema constraints, real transaction/locking behaviour, Redis/RQ serialization or scheduler operation, multi-process worker execution, network timeouts against a live receiver, reverse-proxy behaviour, deployment configuration, or end-to-end operation on live infrastructure. A successful unit test is evidence for the tested code path, not a production-readiness or security certification.
