# IntegrationHub — User Stories and Acceptance Criteria

## Purpose and status conventions

These stories translate the current IntegrationHub API into testable user outcomes. They are based on the reviewed main-branch routes, services, schemas, models and tests.

- Implemented: the corresponding behaviour exists in main.
- Evidence-limited: implementation exists, but a dedicated end-to-end or service-level test was not identified on main.
- Proposed: not currently implemented or not evidenced.

Acceptance criteria define intended observable behaviour. A criterion is not UAT-passed unless a genuine UAT execution record exists.

## US-01 — Create and manage an integration

As an integration administrator, I want to create and manage an integration under my account, so that I can group credentials and webhook subscriptions for a connected service.

Business value: establishes an ownership boundary and a manageable unit of connectivity.

Preconditions: registered, active user authenticated with a valid access JWT.

Implementation: Integration routes (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/integrations.py), service (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/integration_service.py), repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/integration_repository.py).

Endpoints: POST/GET /api/v1/integrations; GET/PATCH/DELETE /api/v1/integrations/{integration_id}; POST /api/v1/integrations/{integration_id}/enable; POST /api/v1/integrations/{integration_id}/disable.

Acceptance criteria
1. A valid create request returns HTTP 201 and an integration representation with an identifier and owner association.
2. A user can list only integrations whose owner_id matches the authenticated user.
3. A user can read or update an integration only when both integration ID and owner ID match.
4. Enable and disable operations persist is_enabled state.
5. A request for another user's integration returns a not-found/authorization-safe domain response rather than exposing its data.
6. List pagination enforces limit 1–100 and offset greater than or equal to zero.

Negative scenarios: missing/invalid JWT; unknown integration ID; another user's ID; invalid pagination.

Automated evidence on main: no dedicated integration-route ownership test was identified. The repository and service implement the owner filter. The current CI suite passed overall, but that does not prove each route acceptance path.

Status: Implemented; route-level evidence limited.

## US-02 — Create and inspect an integration-scoped API key

As an integration administrator, I want to create and list machine credentials for one integration, so that an application can authenticate without using a human user's JWT.

Business value: separates machine authentication from human administration.

Preconditions: valid user JWT and an integration owned by that user.

Implementation: API-key routes (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/api_keys.py), service (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/api_key_service.py), repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/api_key_repository.py), security primitives (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/core/security.py).

Endpoints: POST/GET /api/v1/integrations/{integration_id}/api-keys.

Acceptance criteria
1. Creation succeeds only for an integration owned by the caller.
2. A newly generated high-entropy raw key is returned in the creation response.
3. Only the key hash and a non-secret identifying prefix are persisted; the raw secret is not included in persistence values.
4. Listing returns identifying metadata, not the raw key.
5. A key authenticates only the integration to which it is attached.
6. A key for an inactive integration is rejected.

Negative scenarios: caller does not own integration; missing API key; unknown or modified key; inactive key; disabled integration.

Automated evidence on main: test_security_primitives.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_security_primitives.py) covers key generation and deterministic hashing. test_api_key_security.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_api_key_security.py) covers key creation hashing, owner validation, authentication binding, revoked-key rejection and disabled-integration rejection using repository fakes.

Status: Implemented; service-level security coverage exists. Full rotation/delete route acceptance remains UAT-pending.

## US-03 — Rotate or revoke a machine credential

As an integration administrator, I want to replace a compromised or ageing API key, so that future requests use a new credential and the previous key stops authenticating.

Business value: supports credential compromise response and controlled replacement.

Preconditions: valid user JWT, owned integration and a key belonging to that integration.

Implementation: API-key route (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/api_keys.py), APIKeyService (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/api_key_service.py), APIKeyRepository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/api_key_repository.py).

Endpoints: POST /api/v1/integrations/{integration_id}/api-keys/{api_key_id}/rotate; DELETE /api/v1/integrations/{integration_id}/api-keys/{api_key_id}.

Acceptance criteria
1. Rotation verifies parent integration ownership and membership of the old key.
2. Rotation sets the previous key inactive and records revoked_at.
3. Rotation generates and persists a new key hash and prefix, and returns the new raw key only in the rotation response.
4. The previous raw key fails subsequent machine authentication.
5. The new key authenticates the same integration.
6. DELETE removes the selected key row; it is not the same retention behaviour as rotation.

Negative scenarios: key belongs to a different integration; unknown key ID; previous key presented after rotation; caller does not own integration.

Automated evidence on main: test_api_key_security.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_api_key_security.py) verifies revoked-key rejection and does not touch last-used metadata; repository/service code implements rotation and delete. A complete API rotation endpoint journey (new key works, old key fails, permissions) remains unverified by UAT.

Status: Implemented; service-level authentication/revocation tests exist; end-to-end rotation UAT remains NOT EXECUTED.

## US-04 — Register a webhook subscription

As an integration administrator, I want to register a destination URL and event type, so that matching events can be delivered to the receiving service.

Business value: makes event subscriptions configurable without hard-coding each receiver.

Preconditions: valid user JWT and owned integration.

Implementation: Webhook schema (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/schemas/webhook.py), routes (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/webhooks.py), service (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/webhook_service.py), secret encryption (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/utils/webhook_secrets.py).

Endpoint: POST /api/v1/integrations/{integration_id}/webhooks.

Acceptance criteria
1. The caller must own the integration.
2. The request must include a valid HTTP URL and event type matching configured pattern and length constraints.
3. URL validation rejects local/private/reserved or otherwise non-public destinations; production requires HTTPS.
4. The system generates a signing secret and persists its encrypted representation.
5. The creation response exposes the signing secret; subsequent listing does not expose it.
6. The persisted webhook is associated with the requested integration and event type.
7. Rate-limit policy applies to webhook creation.

Negative scenarios: invalid URL; local/private destination; HTTP destination in production; malformed event type; caller does not own integration.

Automated evidence on main: test_webhook_security.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_webhook_security.py) covers URL validation and canonical HMAC generation; test_webhook_encryption.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_webhook_encryption.py) covers encryption. A full route-level registration flow test was not identified.

Status: Implemented; route-level evidence limited.

## US-05 — Deactivate a webhook subscription

As an integration administrator, I want to deactivate a webhook that is no longer required, so that future matching events are no longer sent to that destination.

Business value: allows a receiver to be retired without deleting its historical delivery context.

Preconditions: valid user JWT, owned integration and webhook belonging to that integration.

Implementation: Webhook routes (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/webhooks.py), service (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/webhook_service.py), repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/webhook_repository.py).

Endpoint: DELETE /api/v1/integrations/{integration_id}/webhooks/{webhook_id}.

Acceptance criteria
1. The service verifies ownership of the integration.
2. The selected webhook must belong to that integration.
3. Deactivation sets is_active to false rather than physically deleting the webhook row.
4. New event fan-out selects only active webhooks matching integration and event type.
5. A delivery worker encountering an inactive destination does not send the request.
6. The endpoint returns HTTP 204 on successful deactivation.

Negative scenarios: webhook belongs to another integration; unknown webhook ID; caller does not own parent integration.

Automated evidence on main: service/repository implementation exists. A dedicated webhook deactivation endpoint test was not identified.

Status: Implemented; direct endpoint evidence limited.

## US-06 — Submit an event from a machine client

As an application developer, I want to submit an event using an integration API key, so that IntegrationHub can fan it out to active subscriptions.

Business value: provides a single authenticated event-intake interface.

Preconditions: active integration, valid integration-scoped API key and at least one matching active webhook for delivery.

Implementation: dependencies (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/core/deps.py), webhook routes (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/webhooks.py), request schema (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/schemas/webhook.py), service (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/webhook_service.py).

Endpoint: POST /api/v1/events/trigger.

Acceptance criteria
1. Request must provide X-API-Key and Idempotency-Key headers.
2. API key must resolve to an active key attached to an enabled integration.
3. Event type and payload must pass request schema validation.
4. Matching active webhooks receive persisted delivery intents.
5. Endpoint returns HTTP 202 after delivery intents have been persisted.
6. Response returns event type, delivery IDs and event IDs.
7. API request does not perform receiver HTTP delivery inline.

Negative scenarios: missing API key; revoked/unknown key; disabled integration; missing/empty idempotency key; key over 255 characters; malformed event type or payload.

Automated evidence on main: test_webhook_integration.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_webhook_integration.py) exercises service-level fan-out and idempotency persistence. Dedicated route-level event-intake tests were not identified.

Status: Implemented; route-level evidence limited.

## US-07 — Prevent duplicate event creation through idempotency

As an application developer, I want repeated submissions with the same idempotency key and payload to resolve to the existing delivery intent, so that client retries do not create duplicate event records.

Business value: reduces duplicate event creation caused by caller retries.

Preconditions: valid event request, active integration and matching webhook.

Implementation: WebhookService (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/webhook_service.py), delivery repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/webhook_repository.py), delivery model (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/models/webhook_delivery.py).

Acceptance criteria
1. Idempotency key is non-empty and at most 255 characters.
2. Uniqueness is enforced per webhook subscription.
3. Concurrent requests with the same key resolve to one persisted delivery row for that webhook.
4. Reuse with a different event type or payload raises a conflict.
5. All webhook deliveries from one accepted fan-out share one event_id.
6. Retries preserve the original event_id while each attempt receives a distinct delivery ID.

Negative scenarios: empty key; over-length key; same key with changed payload; concurrent duplicate inserts.

Automated evidence on main: the following tests in test_webhook_integration.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_webhook_integration.py) cover concurrent idempotency, changed-payload conflict, fan-out event ID and retry event ID: test_concurrent_idempotency_key_creates_one_delivery, test_service_rejects_idempotency_key_reuse_with_different_payload, test_fanout_uses_one_event_id_for_all_subscribers, test_retry_attempts_retain_the_same_event_id.

Status: Implemented; PostgreSQL integration coverage exists.

## US-08 — Deliver a signed webhook asynchronously

As a receiver/service owner, I want event notifications to arrive with a verifiable signature and stable event identity, so that I can authenticate the sender and deduplicate repeated deliveries.

Business value: improves receiver trust and makes the at-least-once contract actionable.

Preconditions: active webhook, persisted pending delivery, running worker/dispatcher and reachable public destination.

Implementation: delivery job (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/workers/webhook_delivery_job.py), HMAC signer (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/utils/hmac_signer.py), pinned HTTP (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/utils/pinned_http.py), outbox dispatcher (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/workers/outbox_dispatcher.py).

Acceptance criteria
1. Worker claims a pending attempt before sending.
2. It validates the destination and pins a validated public IP for the outbound connection.
3. It sends canonical JSON with X-IntegrationHub-Signature, X-IntegrationHub-Event, X-IntegrationHub-Event-ID and X-IntegrationHub-Delivery-Id.
4. Event ID remains stable across retries; each attempt has a distinct delivery ID.
5. A 2xx response is stored as SUCCESS with response code, bounded response snippet, duration and delivered_at.
6. Redirects are not followed and production destinations must use HTTPS.
7. Receiver-side deduplication uses the stable event ID; exactly-once processing is not promised.

Negative scenarios: invalid destination; DNS failure; timeout; TLS error; non-2xx response; inactive webhook; secret decryption failure.

Automated evidence on main: canonical signature logic is covered by test_webhook_security.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_webhook_security.py); pinned connection behaviour by test_pinned_http.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_pinned_http.py). tests/test_webhook_payload_body.py exercises successful delivery and the byte-identical HMAC/request body contract against PostgreSQL with a controlled HTTP stub.

Status: Implemented; full worker delivery and live receiver acceptance evidence limited.

## US-09 — Retry transient delivery failures

As an operations engineer, I want eligible transient failures to be retried automatically with bounded backoff, so that temporary receiver or network problems do not immediately require manual intervention.

Business value: improves resilience to transient failures while bounding repeated work.

Preconditions: a pending attempt is claimed by the worker and delivery fails with a retryable condition.

Implementation: delivery job (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/workers/webhook_delivery_job.py), settings (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/core/config.py).

Acceptance criteria
1. HTTP 408, 425, 429 and 5xx responses are retryable.
2. Network errors and temporary DNS resolution failures are retryable.
3. Other HTTP 4xx responses and redirects are not automatically retried.
4. Retry delay grows exponentially from configured base and is capped by configured maximum with bounded jitter.
5. Default maximum retry attempts is five unless configuration overrides it.
6. Each automatic retry creates a new delivery row with the next attempt_number and same event_id.
7. The failed attempt remains in history.
8. Once the retryable attempt reaches the configured maximum, its status becomes EXHAUSTED and no further automatic attempt is scheduled.

Negative scenarios: non-retryable 400/401/404/3xx; retry limit reached; future retry time not yet due.

Automated evidence on main: test_webhook_retry_policy.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_webhook_retry_policy.py) tests status classification and delay bounds; test_outbox_integration.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_outbox_integration.py) tests that future retry rows are not enqueued. tests/test_webhook_payload_body.py verifies atomic retry-row creation for a 503 response and no automatic retry for a permanent 400 response.

Status: Implemented; policy tests exist, worker-path evidence limited.

## US-10 — Manually retry a failed delivery

As an integration administrator, I want to request another attempt for a failed or exhausted delivery, so that I can recover after correcting a receiver-side problem.

Business value: gives an operator a controlled recovery action.

Preconditions: valid user JWT; webhook belongs to an owned integration; selected delivery belongs to that webhook and has FAILED or EXHAUSTED status.

Implementation: WebhookService.retry_delivery (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/webhook_service.py), retry route (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/webhooks.py).

Endpoint: POST /api/v1/integrations/{integration_id}/webhooks/{webhook_id}/deliveries/{delivery_id}/retry.

Acceptance criteria
1. Caller must own the integration and webhook must belong to it.
2. Delivery must belong to selected webhook.
3. Only FAILED or EXHAUSTED deliveries are eligible.
4. SUCCESS and PENDING attempts cannot be manually retried.
5. A new pending delivery row is returned with the original event_id and payload.
6. Endpoint returns HTTP 202.
7. Prior attempt remains in the database.

Negative scenarios: unknown delivery; delivery from another webhook; successful or pending delivery; caller does not own integration.

Automated evidence on main: service implementation exists. A dedicated test of the retry endpoint and owner/status checks was not identified. Existing event integration tests verify event ID preservation at repository level, not the manual retry API.

Status: Implemented; direct endpoint test evidence limited.

## US-11 — Inspect delivery status and attempt history

As an operations or integration administrator, I want to view paginated delivery history for a webhook, so that I can identify failed, pending and exhausted attempts and decide what to do next.

Business value: makes delivery outcomes inspectable without querying the database directly.

Preconditions: valid user JWT, owned integration and webhook.

Implementation: delivery history route (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/webhooks.py), repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/webhook_repository.py), response schema (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/schemas/webhook.py), model (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/models/webhook_delivery.py).

Endpoint: GET /api/v1/integrations/{integration_id}/webhooks/{webhook_id}/deliveries.

Acceptance criteria
1. User can list attempts only for a webhook in an owned integration.
2. Results are ordered by created_at descending.
3. Pagination accepts limit 1–100 and non-negative offset.
4. Response exposes status, event identity, attempt number, response code, error message, duration, created_at, delivered_at and next_retry_at.
5. Response does not expose raw API keys or webhook signing secrets.
6. Failed attempts remain available after automatic retry is scheduled.

Negative scenarios: invalid owner; unknown webhook; invalid pagination; delivery ID belonging to another webhook.

Automated evidence on main: data model and repository implementation exist. No dedicated delivery-history endpoint test was identified.

Status: Implemented; direct endpoint evidence limited.

## US-12 — Protect webhook signing secrets and rotate encryption keys safely

As a platform maintainer, I want webhook signing secrets encrypted at rest and encryption keys rotated with an overlap period, so that database exposure and key rotation do not unnecessarily expose receiver credentials.

Business value: reduces credential exposure and supports controlled cryptographic maintenance.

Preconditions: valid active Fernet key configured; prior keys available during rotation.

Implementation: secret utilities (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/utils/webhook_secrets.py), rotation command (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/utils/rotate_webhook_secrets.py), security guide (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/security.md).

Acceptance criteria
1. Newly registered webhook signing secrets are encrypted before database persistence.
2. Stored encrypted values are versioned.
3. Decryption accepts active and configured previous keys.
4. Rotation re-encrypts values under the new active key while the previous key remains configured.
5. Previous key is removed only after persisted secrets have been re-encrypted and delivery has been verified.
6. In production, plaintext legacy secrets are not accepted.
7. Decryption failure does not silently send an unsigned webhook; the attempt is marked EXHAUSTED.

Negative scenarios: missing key; invalid Fernet key; previous key removed too early; corrupted ciphertext; plaintext in production.

Automated evidence on main: test_webhook_encryption.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_webhook_encryption.py) covers encryption, previous-key rotation and production plaintext rejection.

Status: Implemented; deployment-level rotation acceptance remains a separate operational task.

## US-13 — Monitor service health and operational measurements

As an operations engineer, I want to distinguish API liveness, dependency readiness, queue depth and delivery outcomes, so that I can identify whether an issue is with the service, infrastructure or webhook receiver.

Business value: improves diagnosis and supports operational decisions.

Preconditions: running API, database and Redis; production metrics token configured.

Implementation: health routes (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/health.py), metrics route (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/metrics.py), metric definitions (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/core/metrics.py), operations guide (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/operations.md).

Endpoints: GET /api/v1/health/live; GET /api/v1/health/ready; GET /api/v1/metrics.

Acceptance criteria
1. Liveness returns process status without requiring database or Redis.
2. Readiness returns healthy only when both PostgreSQL and Redis checks succeed.
3. Readiness returns HTTP 503 and non-sensitive dependency status when either dependency is unavailable.
4. Production metrics require a valid X-Metrics-Token.
5. Current metrics expose HTTP request count/duration, RQ queue depth, delivery status-row counts, retry-attempt count and average recorded delivery duration.
6. Documentation states that p50/p95, pending-queue age and recovery-time measures are not currently exported.

Negative scenarios: missing/incorrect production metrics token; PostgreSQL unavailable; Redis unavailable.

Automated evidence on main: test_health.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_health.py) covers liveness and database-readiness failure; test_metrics_auth.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_metrics_auth.py) covers missing production metrics token; test_rate_limit.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_rate_limit.py) covers fail-closed behaviour.

Status: Implemented; operational metric coverage partial.

## US-14 — Recover pending work after queue or worker interruption

As an operations engineer, I want committed delivery intents to remain recoverable after queue publication or worker interruption, so that accepted events are not silently lost when Redis/RQ is temporarily unavailable.

Business value: preserves accepted work across execution-transport interruptions.

Preconditions: delivery intent committed to PostgreSQL; dispatcher running in worker process.

Implementation: outbox dispatcher (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/workers/outbox_dispatcher.py), worker lifecycle (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/workers/worker.py), delivery repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/webhook_repository.py), operations guide (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/operations.md).

Acceptance criteria
1. Delivery intent is committed before queue publication is attempted.
2. If queue enqueue fails, transaction rolls back the queue-enqueued marker and leaves the row pending.
3. Dispatcher selects only due pending rows not already claimed or marked enqueued.
4. A stale queue/processing lease older than configured processing lease can be cleared for redispatch.
5. When the worker process is restarted, its dispatcher resumes scanning persisted pending rows.
6. Readiness reports Redis dependency failure without exposing secrets.
7. A real recovery drill records outage start, service restoration and oldest pending work before/after recovery.

Negative scenarios: Redis unavailable at enqueue; worker stopped; queue job lost after lease; stale processing timestamp; PostgreSQL unavailable.

Automated evidence on main: test_outbox_integration.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_outbox_integration.py) covers enqueue marker, duplicate publish avoidance, enqueue failure rollback and due-row selection; test_redis_integration.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_redis_integration.py) covers an atomic Redis rate counter. These are not a complete worker-kill/Redis-outage recovery drill.

Status: Core recovery mechanism implemented; live interruption/recovery acceptance not executed.

## Cross-story acceptance rules

- Human management operations use JWT; event submission uses an integration API key.
- Integration ownership must be enforced at service/repository boundaries, not assumed from client-supplied IDs.
- Delivery is at least once. Receiver-side deduplication by event_id remains necessary.
- Automatic retry attempts and manual retries must be analysed at event-chain level where appropriate.
- Any unexecuted UAT scenario remains NOT EXECUTED, even if related unit or integration tests pass.
- Proposed improvements must not be described as implemented.

## Test inventory and evidence limits

The main test suite includes API-key service security tests and PostgreSQL-backed worker outcome tests. Live receiver validation, deployment, process-interruption drills, and UAT results remain separate evidence requirements.

