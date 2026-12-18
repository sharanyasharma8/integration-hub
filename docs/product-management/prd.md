# IntegrationHub — Product Requirements Document

## Purpose and evidence boundary

This PRD describes the product represented by the repository's current implementation. It converts the implemented API and delivery workflow into product requirements while separating verified repository behaviour from proposed improvements.

Implementation status: The main branch contains the authentication, integration, webhook, catalog, and worker capabilities described below. The CI workflow validates Python and Java tests, PostgreSQL migrations and integration behaviour, lint, and runtime image builds.

This is automated engineering evidence, not customer research, UAT, a penetration test, a load test, or proof of production deployment.

The product problem and personas below are a design hypothesis derived from the system's scope. No external customer interviews, market sizing, paid customer usage or production outcome data are represented.

## Product overview

IntegrationHub is an API-based backend integration platform. It allows an authenticated user to create an integration, issue machine credentials scoped to that integration, register webhook subscriptions, and accept events from an integration client. The platform persists delivery intent in PostgreSQL, dispatches pending work through a recoverable outbox to Redis/RQ, sends signed HTTP requests, and retains delivery-attempt records.

The product is organised around four capabilities:

1. Integration and credential management: user-owned integrations and integration-scoped API keys.
2. Event subscription and intake: event-specific webhook subscriptions and authenticated event submission.
3. Reliable outbound delivery: persisted delivery intent, asynchronous dispatch, HMAC signing, bounded retries and attempt history.
4. Operational visibility: health/readiness checks, delivery history, queue depth, delivery-status counts and request metrics.

The repository exposes a REST API with generated OpenAPI documentation. It does not establish a separate customer-facing web dashboard.

## Problem statement

Product problem hypothesis: teams connecting independent services need a controlled way to register event destinations, authenticate machine clients, receive signed event notifications, and investigate delivery failures. Implementing these concerns independently in every integration can produce inconsistent credential handling, fragile delivery logic, duplicate-processing risks and limited operational visibility.

IntegrationHub addresses this hypothesis by centralising integration ownership, API-key handling, webhook subscriptions, event fan-out, durable delivery intent, HMAC signing, retry policy and delivery history behind a versioned API.

This is a product hypothesis based on the repository's design. It is not a claim that customer discovery has validated demand or quantified time/cost savings.

## Target users and personas

| Persona | Primary need | Product interaction | Expected value |
|---|---|---|---|
| Integration administrator | Create and maintain integrations and subscriptions owned by their account | JWT-authenticated integration and webhook management endpoints | Controlled configuration and ownership boundaries |
| Application developer / integration engineer | Submit events from a machine client | Integration-scoped API key and event-trigger endpoint | Consistent event intake and signed delivery |
| Receiver / service owner | Verify event authenticity and safely handle repeated delivery | HMAC signature, stable event ID and receiver-side deduplication | Verifiable messages with a documented at-least-once contract |
| Operations / support engineer | Identify pending, failed and exhausted delivery attempts | Delivery history, health/readiness and metrics | Better diagnosis and recovery decisions |
| Security / platform maintainer | Protect credentials and outbound network boundaries | Key hashing, secret encryption, URL validation, pinned connections and redacted logs | Reduced exposure and clearer control boundaries |

These are intended product roles, not externally assigned customers or named owners.

## Product objectives

### Primary objectives

- Provide a clear lifecycle for integrations owned by authenticated users.
- Scope machine credentials and webhook subscriptions to an integration.
- Require an API key and idempotency key for event submission.
- Persist event delivery intent before asynchronous queue publication.
- Sign outbound payloads and provide stable event identity across retries.
- Apply an explicit retry policy and retain delivery attempt outcomes.
- Allow owners to inspect delivery history and manually retry eligible failures.
- Expose enough health and operational information to distinguish service readiness from delivery outcomes.

### Non-goals for this release

- A visual integration builder or end-user dashboard.
- An organisation hierarchy above the current User → Integration ownership model.
- Exactly-once HTTP delivery.
- Guaranteed delivery to a receiver that remains unavailable indefinitely.
- A managed customer support or incident-management workflow.
- Formal security certification or independent penetration-test claims.
- A production availability, throughput or latency SLA.
- A general-purpose event broker or arbitrary workflow engine.

## Product workflow

1. A user registers or logs in and obtains JWT access credentials.
2. The user creates an integration. Integrations are queried and mutated within that user's ownership boundary.
3. The user creates an API key for the integration. The raw key is returned by creation/rotation; its SHA-256 hash and non-secret prefix are persisted.
4. The user registers a webhook for an event type and destination URL. A signing secret is generated and returned in the creation response; an encrypted representation is stored.
5. A machine client submits an event using the integration's API key and a required Idempotency-Key header.
6. IntegrationHub creates or retrieves one delivery intent per matching active webhook and commits those intents to PostgreSQL.
7. The outbox dispatcher publishes due pending rows to Redis/RQ. The API does not perform outbound delivery inline.
8. The worker claims an attempt, validates and resolves the destination, pins a public IP for the connection, decrypts the signing secret, signs the canonical JSON payload and sends the request.
9. A 2xx response is recorded as success. Retryable failures create a subsequent attempt row with the same event ID and a scheduled retry time. Non-retryable or exhausted attempts are recorded without another automatic retry.
10. The owner can inspect delivery history and request a manual retry for a failed or exhausted delivery.

## Functional requirements

Status meanings:
- Implemented in main: corresponding application logic and API/model paths exist on the reviewed main branch.
- Implemented; evidence limited: implementation exists, but the main-branch test suite does not directly exercise the complete user-facing flow.
- Proposed: not currently implemented or not evidenced.

| ID | Requirement | Expected behaviour | Repository evidence | Status |
|---|---|---|---|---|
| FR-01 | Integration lifecycle | Authenticated users can create, list, view, update, enable, disable and delete their integrations | Integration routes (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/integrations.py), service (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/integration_service.py), repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/integration_repository.py) | Implemented |
| FR-02 | Ownership enforcement | Integration, key and webhook operations are scoped to the authenticated owner and parent integration | Integration repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/integration_repository.py), API-key service (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/api_key_service.py), webhook service (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/webhook_service.py) | Implemented; direct route tests limited |
| FR-03 | Machine authentication | Event-trigger requests authenticate through an integration-scoped X-API-Key header | Dependencies (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/core/deps.py), API-key service (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/api_key_service.py) | Implemented |
| FR-04 | API-key lifecycle | Keys can be created, listed, rotated and deleted; rotation deactivates the prior key and creates a new key | API-key routes (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/api_keys.py), repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/api_key_repository.py) | Implemented; service-level API-key ownership, authentication and revoked-key tests are now in main (tests/test_api_key_security.py); route-level UAT remains unexecuted |
| FR-05 | Webhook lifecycle | An owner can register, list and deactivate a webhook destination for an event type | Webhook schemas (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/schemas/webhook.py), routes (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/webhooks.py), repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/webhook_repository.py) | Implemented |
| FR-06 | Event intake | An authenticated integration client can submit a typed event and payload with a required Idempotency-Key | Webhook routes (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/webhooks.py), service (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/webhook_service.py) | Implemented |
| FR-07 | Idempotency | A repeated key for a webhook resolves to the existing delivery; reuse with a different event type or payload returns a conflict | Delivery repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/webhook_repository.py), delivery model (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/models/webhook_delivery.py) | Implemented; PostgreSQL tests exist |
| FR-08 | Durable asynchronous delivery | Delivery intents are committed to PostgreSQL and dispatched asynchronously to Redis/RQ | Outbox dispatcher (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/workers/outbox_dispatcher.py), worker (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/workers/worker.py) | Implemented; enqueue rollback/recovery-selection tests exist |
| FR-09 | Signed outbound delivery | Outbound requests include HMAC-SHA256 signature, event type, stable event ID and per-attempt delivery ID | Delivery worker (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/workers/webhook_delivery_job.py), HMAC signer (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/utils/hmac_signer.py) | Implemented; primitive tests exist, full live receiver acceptance not established |
| FR-10 | Automatic retries | Selected network/DNS/transient HTTP failures are retried with bounded exponential delay and jitter; attempts stop at configured maximum | Delivery worker (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/workers/webhook_delivery_job.py), configuration (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/core/config.py) | Implemented; policy tests exist |
| FR-11 | Delivery inspection | Owners can retrieve paginated delivery-attempt history for a webhook | Webhook routes (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/webhooks.py), repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/webhook_repository.py), model (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/models/webhook_delivery.py) | Implemented; direct endpoint acceptance coverage limited |
| FR-12 | Manual retry | Owners can request another delivery for an attempt in FAILED or EXHAUSTED state | Webhook service (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/webhook_service.py), routes (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/webhooks.py) | Implemented; dedicated endpoint test not identified on main |
| FR-13 | Health and operational visibility | Liveness/readiness and token-protected metrics expose process/dependency and selected delivery measurements | Health routes (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/health.py), metrics route (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/metrics.py), metric definitions (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/core/metrics.py) | Implemented; measurement coverage partial |
| FR-14 | Recovery and safe operations | Pending intents remain in PostgreSQL; stale queue/processing leases can be cleared for redispatch when the dispatcher is running | Outbox dispatcher (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/workers/outbox_dispatcher.py), operations guide (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/operations.md) | Implemented; full worker-kill/restart acceptance remains unverified |

## Non-functional requirements

| Area | Requirement | Current control / evidence | Remaining acceptance need |
|---|---|---|---|
| Security | Never persist raw API keys | API-key generation and SHA-256 hash persistence | Service-level API-key hashing, ownership, authentication and revoked-key tests are in tests/test_api_key_security.py; direct route/UAT coverage remains outstanding |
| Security | Encrypt webhook signing secrets at rest | Versioned Fernet encryption and previous-key support | Exercise a real deployment key rotation and verify delivery afterwards |
| Security | Reject unsafe webhook destinations | URL schema validation; worker repeats DNS validation and pins the resolved address | Perform controlled deployment-level outbound-network test |
| Security | Require HTTPS for production webhook targets | Production settings require HTTPS | Verify deployed environment configuration |
| Security | Redact sensitive request/log data | Request logging and redaction tests | Review real deployment log samples without exposing credentials |
| Reliability | Persist delivery intent before queue publication | PostgreSQL transactional outbox | Run a controlled outage/recovery drill with real Redis and worker processes |
| Reliability | Avoid exactly-once claims | At-least-once contract and stable event identity | Validate receiver-side deduplication in a controlled integration |
| Reliability | Bound retries and network waits | Configurable retry cap, delay ceiling, outbound timeout and response-body cap | Set operational alert thresholds from measured data |
| Observability | Distinguish health from event outcomes | Liveness/readiness and delivery metrics | Add queue-age, percentile and recovery instrumentation |
| Performance | Bound request/response resource use | Configurable outbound timeout and response-body cap | Establish workload-based latency/throughput targets |
| Maintainability | Run automated quality and integration checks | CI compiles, lints, builds, migrates and tests with PostgreSQL 16 and Redis 7 | Keep tests current as features change |
| Availability | Recover pending work after worker/queue interruptions | PostgreSQL outbox and lease logic | No production availability SLA or recovery-time guarantee established |

Numeric performance, availability and delivery targets are not invented. They require a measured baseline and an explicitly approved product target.

## Security and delivery semantics

### Credential boundaries

- Human administration routes require a JWT-authenticated user.
- Machine event intake requires an API key.
- An API key is scoped to one integration, not to individual event types or finer-grained actions.
- The raw API key is returned at creation/rotation; persisted data contains its hash and prefix.
- API-key rotation deactivates the prior key and creates a new key. The DELETE API-key route deletes the row rather than retaining a revoked record.
- A webhook signing secret is generated at registration and returned in that creation response; the stored secret is encrypted.

### Delivery guarantees

The delivery contract is at least once, not exactly once. A receiver may process an HTTP request and the sender may time out before receiving the response. The sender can retry, so receiver-side deduplication is required.

- Idempotency-Key is required for event submission and is unique per webhook subscription.
- Reusing an idempotency key with a different event type or payload is rejected as a conflict.
- Fan-out deliveries for one accepted event share an event_id.
- Each attempt has a distinct delivery row and delivery ID.
- Automatic retries retain the event_id and increase attempt_number.
- A manual retry creates another row for the same event_id; its row-level attempt_number uses the repository default, so attempt_number alone is not a complete lifetime retry counter for a manually retried chain.

### Retry policy represented by current configuration

The current default configuration sets maximum retry attempts to 5, base delay to 10 seconds, maximum delay to 3,600 seconds, outbound timeout to 10 seconds and maximum response-body capture to 4,096 bytes.

Retryable HTTP statuses are 408, 425, 429 and 5xx. Network and temporary DNS resolution failures are retryable. Other HTTP 4xx responses and redirects are not automatically retried. Delay uses exponential growth with bounded random jitter. These are configurable defaults, not a delivery-time guarantee.

## Product constraints and dependencies

- PostgreSQL is the durable store for users, integrations, keys, webhooks and delivery attempts.
- Redis/RQ transports work to a separate worker process; Redis is not the durable source of delivery intent.
- The outbox dispatcher runs as part of the worker process. If the worker is stopped, it cannot dispatch until restarted.
- Production rate limiting fails closed when Redis is unavailable; readiness also checks PostgreSQL and Redis.
- Delivery depends on receiver availability, DNS resolution, TLS negotiation and configured network timeout.
- Receiver deduplication by X-IntegrationHub-Event-ID is an integration responsibility.
- The checked-in Render Blueprint uses paid resources. The repository README states that deployment has not been performed from the reviewed change.
- No customer-facing UI, enterprise tenant layer, support process or production operating history is evidenced.

## Product acceptance criteria

The product baseline is acceptable for a technical portfolio demonstration when:
1. An authenticated user can create and manage only their own integrations.
2. API keys are integration-scoped, hash-stored and rejected after rotation/deactivation.
3. Webhook registrations are ownership-scoped and signing secrets are encrypted at rest.
4. A valid event request requires an active integration API key and a non-empty Idempotency-Key.
5. Repeated idempotency keys do not create another delivery for the same webhook; changed-payload reuse returns a conflict.
6. Delivery intent is committed to PostgreSQL before asynchronous dispatch.
7. Outbound delivery signs the canonical payload and preserves event identity across attempts.
8. Retryable failures follow configured policy; non-retryable failures do not loop.
9. Delivery outcomes remain inspectable by the integration owner.
10. Automated tests and operational checks pass for the relevant implementation paths.
11. UAT, live deployment, load testing and operational recovery claims are made only when their own evidence exists.

## Limitations and open product questions

- No external user research or validated demand evidence is included.
- No production deployment or receiver compatibility report is established by the reviewed repository state.
- No exactly-once guarantee exists; receiver-side deduplication is required.
- API keys provide integration-level rather than fine-grained scopes, and no key expiry policy is evident.
- Deleting an API-key row removes that record; rotation is the path that records the old key as inactive.
- A manual retry starts a new delivery row with the model's default attempt_number, which limits attempt_number as a lifetime metric across manual retries.
- The metrics endpoint exposes selected aggregate measurements, not a complete delivery analytics or alerting system.
- Queue-age, p50/p95 delivery latency and recovery-time metrics are not currently exported as dedicated product metrics.
- Main now includes API-key service security tests and PostgreSQL-backed delivery-worker tests for success, retryable 503 and permanent 400 outcomes. The outbound receiver is mocked in those tests; live external receiver acceptance and route-level UAT remain unverified.
- No formal UAT execution records were identified.

## Source evidence index

| Product area | Primary implementation and evidence |
|---|---|
| Integration lifecycle | Routes (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/integrations.py), service (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/integration_service.py), repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/integration_repository.py) |
| API keys and authentication | Routes (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/api_keys.py), service (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/api_key_service.py), repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/api_key_repository.py), dependencies (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/core/deps.py) |
| Webhook registration and schemas | Routes (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/webhooks.py), schemas (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/schemas/webhook.py), service (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/webhook_service.py) |
| Delivery persistence and idempotency | Repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/webhook_repository.py), delivery model (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/models/webhook_delivery.py) |
| Outbox and worker | Dispatcher (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/workers/outbox_dispatcher.py), delivery job (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/workers/webhook_delivery_job.py), worker (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/workers/worker.py) |
| URL safety and secret encryption | URL safety (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/utils/url_safety.py), pinned HTTP (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/utils/pinned_http.py), secret utility (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/utils/webhook_secrets.py) |
| Operations and metrics | Operations guide (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/operations.md), health route (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/health.py), metrics route (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/metrics.py), security guide (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/security.md) |
| Automated testing | CI workflow (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/.github/workflows/ci.yml), tests (Link: https://github.com/sharanyasharma8/integration-hub/tree/main/tests) |
| API-key and delivery-worker tests | Covered by service-level security tests and PostgreSQL-backed worker outcome tests in the main test suite |

## Change control

This document describes the reviewed main-branch baseline. Requirements marked proposed or evidence-limited must be updated only after the relevant code, tests or operational evidence is accepted. Do not change status based solely on a documentation edit or a passing source-only check.
