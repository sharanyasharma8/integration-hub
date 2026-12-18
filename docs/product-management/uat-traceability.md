# IntegrationHub — UAT and Requirements Traceability

## Purpose

This matrix traces product objectives into requirements, user stories, acceptance scenarios, automated test evidence and acceptance status.

It separates:
- Automated unit tests: isolated functions/services, often using mocks or fakes.
- Automated integration tests: application code with disposable PostgreSQL/Redis services or other real dependencies in CI.
- Actual UAT: a person acting in a representative user role executes an agreed scenario in a controlled environment and records observed behaviour and acceptance.

A passing CI run is not UAT. No actual business-user UAT execution record was identified in the reviewed repository.

## Status definitions

| Status | Meaning |
|---|---|
| PASS | Criterion was executed and met its expected result with linked evidence |
| FAIL | Criterion was executed and did not meet expected result |
| WARN | Criterion passed with a documented limitation or caveat |
| REVIEW | Result requires a human decision because semantics or impact are ambiguous |
| PENDING | Work or evidence planned but not executed |
| NOT EXECUTED | No actual UAT execution record exists |
| NOT COVERED ON MAIN | A matching automated test was not identified in the reviewed main-branch test inventory |

Do not assign PASS based only on the existence of a test file or source implementation.

## Repository baseline and CI evidence

The main CI workflow runs compilation, Ruff, deployment-configuration checks, Python and Java image builds, Alembic migrations, historical payload backfill checks, and the Python suite against PostgreSQL and Redis services.

This establishes automated code and integration-test results. It does not establish customer UAT, production deployment, receiver compatibility, sustained throughput, an infrastructure outage drill, external security certification, or business sign-off.

See the CI workflow (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/.github/workflows/ci.yml) and tests directory (Link: https://github.com/sharanyasharma8/integration-hub/tree/main/tests).

## Requirements-to-test traceability matrix

Observed outcome is limited to automated coverage identifiable in main. UAT status remains NOT EXECUTED for every row because no UAT execution record was found.

| Objective / requirement | Story | Acceptance scenario | Main-branch automated evidence | Automated evidence assessment | UAT observed result | UAT status |
|---|---|---|---|---|---|---|
| Integration ownership (FR-01/02) | US-01 | User A creates integration; User B cannot read, update or delete it | integration repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/integration_repository.py); no dedicated route ownership test identified | Implementation exists; direct ownership test not covered on main | No record | NOT EXECUTED |
| API-key creation and ownership (FR-03/04) | US-02 | Owner creates a key; raw value is returned once; only hash is stored; non-owner is rejected | test_security_primitives.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_security_primitives.py) covers generation/hash; tests/test_api_key_security.py covers service-level key hashing, ownership, authentication and revoked-key rejection | Service-level automated coverage added; route-level UAT not executed | No record | NOT EXECUTED |
| API-key rotation/revocation (FR-04) | US-03 | Rotation makes old key inactive and new key valid; deleted key cannot authenticate | API-key repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/api_key_repository.py); revoked-key authentication is covered in tests/test_api_key_security.py; the complete rotate endpoint journey remains a UAT item | Service-level revoked-key rejection is tested; end-to-end rotation and route lifecycle acceptance remain unverified | No record | NOT EXECUTED |
| Webhook registration and URL controls (FR-05) | US-04 | Owner registers event URL; unsafe target, invalid event type or production HTTP rejected | test_webhook_security.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_webhook_security.py), test_webhook_encryption.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_webhook_encryption.py) | URL and secret primitives covered; full route path not identified | No record | NOT EXECUTED |
| Webhook deactivation (FR-05) | US-05 | DELETE sets is_active false and event fan-out excludes the webhook | webhook repository (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/repositories/webhook_repository.py), service (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/webhook_service.py); no dedicated endpoint test identified | Implementation exists; direct deactivation test not covered | No record | NOT EXECUTED |
| Event submission and fan-out (FR-06) | US-06 | Active API key submits event; matching active subscriptions receive persisted intents | test_webhook_integration.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_webhook_integration.py) covers service-level fan-out | Integration-level service behaviour covered; route auth path not fully covered | No record | NOT EXECUTED |
| Idempotency and conflict handling (FR-07) | US-07 | Concurrent same-key submission creates one row; changed payload under same key conflicts | Four named tests in test_webhook_integration.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_webhook_integration.py): concurrent idempotency, changed-payload conflict, fan-out event ID and retry event ID | PostgreSQL integration coverage exists | No record | NOT EXECUTED |
| Durable event dispatch (FR-08) | US-14 | Due pending delivery is queued once; enqueue failure leaves row recoverable | Three tests in test_outbox_integration.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_outbox_integration.py): enqueue marker, enqueue failure rollback and due-row selection | PostgreSQL integration coverage with fake queue; not a live Redis outage drill | No record | NOT EXECUTED |
| Signed outbound delivery (FR-09) | US-08 | Receiver verifies canonical HMAC; request uses pinned address and stable event identity | test_webhook_security.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_webhook_security.py), test_pinned_http.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_pinned_http.py), test_url_safety_pinning.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_url_safety_pinning.py) | Cryptographic and connection primitives covered; complete outbound worker path not covered on main | No record | NOT EXECUTED |
| Automatic retries (FR-10) | US-09 | Transient HTTP/network failure schedules bounded retry; permanent 4xx does not retry; limit exhausts | test_webhook_retry_policy.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_webhook_retry_policy.py) tests status and delay; tests/test_webhook_payload_body.py exercises the PostgreSQL-backed worker path using a controlled HTTP stub | Retry policy and PostgreSQL-backed worker result/retry creation are covered; live receiver acceptance remains unverified | No record | NOT EXECUTED |
| Manual retry (FR-12) | US-10 | Owner retries FAILED/EXHAUSTED delivery; other states/non-owned records rejected | webhook service (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/services/webhook_service.py); no dedicated manual-retry endpoint test identified | Implementation exists; direct endpoint test not covered | No record | NOT EXECUTED |
| Delivery history (FR-11) | US-11 | Owner retrieves paginated attempts; response contains outcome/timing without secrets | webhook routes (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/webhooks.py), delivery model (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/models/webhook_delivery.py); no dedicated endpoint test identified | Implementation exists; endpoint acceptance test not covered | No record | NOT EXECUTED |
| Secret encryption/rotation (NFR security) | US-12 | Stored secret is encrypted; previous key decrypts and rotation writes under active key | Three tests in test_webhook_encryption.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_webhook_encryption.py) cover encryption, overlap rotation and production plaintext rejection | Unit coverage exists; deployed rotation drill not performed | No record | NOT EXECUTED |
| Liveness/readiness/metrics auth (FR-13) | US-13 | Liveness works without dependencies; readiness reports unhealthy safely; production metrics require token | test_health.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_health.py), test_metrics_auth.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_metrics_auth.py), test_rate_limit.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_rate_limit.py) | Automated coverage exists for selected health/auth/fail-closed conditions | No record | NOT EXECUTED |
| Worker/Redis recovery (FR-14) | US-14 | Worker/Redis interruption leaves work durable and restarted dispatcher republishes eligible work | Outbox enqueue-failure tests and test_redis_integration.py (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/tests/test_redis_integration.py) atomic counter test | Component-level evidence only; real process interruption and recovery not covered | No record | NOT EXECUTED |

## Supplemental automated tests — not UAT evidence

The main test suite includes:

- `tests/test_api_key_security.py` exercises API-key hashing, owner checks, authentication binding, revoked-key rejection and disabled-integration rejection using in-memory repository fakes.
- `tests/test_webhook_payload_body.py` exercises the Python delivery worker against PostgreSQL and a controlled HTTP stub. It checks successful delivery, byte-identical request/HMAC behaviour, a retryable HTTP 503 that creates a next attempt transactionally, and a permanent HTTP 400 that does not schedule an automatic retry.
- `tests/test_webhook_encryption.py` covers Fernet and AES-GCM write/read behaviour, webhook-bound AAD, key-ID rotation and fail-closed malformed/tampered envelope handling.

The API-key tests use fakes; the worker-outcome tests use PostgreSQL and stubbed outbound HTTP. These results establish automated code-path evidence, not a real external HTTPS receiver test, Render deployment, process-kill recovery drill, production rollback, or UAT sign-off. UAT remains NOT EXECUTED until a tester records an actual run in a controlled environment.
## UAT execution record template

No actual UAT execution record was present in the reviewed repository. Complete the following only when a real tester executes a scenario in a controlled environment.

| Field | Required record |
|---|---|
| UAT case ID | Unique scenario identifier, e.g. UAT-INT-01 |
| Related story | US-01 through US-14 |
| Tester role | Actual role performing the test; do not invent a person |
| Environment | Local, staging or other named environment |
| Build/commit | Exact deployed or checked-out commit SHA |
| Preconditions | User, integration, key, webhook and dependency state |
| Test steps | Exact reproducible steps |
| Expected result | Story acceptance criteria |
| Observed result | Actual response, persisted state and receiver observation |
| Evidence | Redacted request/response, logs, database output or screenshot |
| Defect reference | GitHub issue/PR if a defect was found |
| Outcome | PASS, FAIL, WARN or REVIEW |
| Executed at | Actual timestamp with timezone |
| Reviewer/approver | Actual person/role if formally reviewed |

Never store raw API keys, JWTs, signing secrets, passwords, full sensitive payloads or unredacted environment variables in UAT evidence.

## Suggested UAT scenarios

| UAT ID | Scenario | Expected result | Required evidence |
|---|---|---|---|
| UAT-01 | Create integration as User A, then access as User B | User A succeeds; User B cannot read/mutate it | Redacted API responses and ownership check |
| UAT-02 | Create, rotate and use API key | New key works; prior key rejected; raw key not shown in listing | Redacted creation/rotation responses and auth result |
| UAT-03 | Register webhook and inspect stored secret representation | Unsafe destination rejected; stored signing secret encrypted | API response and redacted database check |
| UAT-04 | Deactivate webhook and submit matching event | Deactivated webhook excluded from new fan-out | Webhook state and delivery rows |
| UAT-05 | Submit event and repeat same idempotency key/payload | Existing delivery intent reused rather than duplicated | API responses and row count |
| UAT-06 | Reuse key with changed payload | Conflict returned | Redacted API response |
| UAT-07 | Deliver to controlled HTTPS receiver | Signature verifies against canonical body; success persisted | Receiver verification and delivery record |
| UAT-08 | Return transient 5xx, then recover receiver | Retry follows policy and successful attempt preserves event ID | Attempt history and receiver observations |
| UAT-09 | Return non-retryable 4xx | No automatic retry scheduled | Delivery record and queue observation |
| UAT-10 | Exercise retry exhaustion and manual retry | EXHAUSTED recorded; eligible manual retry creates a new row | Attempt history and API response |
| UAT-11 | Stop Redis or interrupt queue publishing | Pending intent remains in PostgreSQL and dispatches after recovery | Outage/restoration timestamps and row/queue evidence |
| UAT-12 | Stop and restart worker | Pending/stale work redispatched after worker resumes | Process timestamps, outbox records and receiver evidence |
| UAT-13 | Rotate encryption key with active/previous overlap | Existing subscriptions continue signing after re-encryption | Redacted rotation log and successful receiver verification |
| UAT-14 | Check liveness/readiness/metrics during dependency changes | Liveness, readiness and metrics auth behave as specified | Probe and metrics responses |

All suggested UAT scenarios remain NOT EXECUTED until their execution records are completed.

## Release traceability rules

1. Source implementation, automated test result, live operational result and UAT result must be separate evidence fields.
2. Link to exact test names rather than merely listing a test directory.
3. If a test exists only on an open branch, label it pending PR integration.
4. If a mocked receiver was used, do not describe the result as live receiver compatibility evidence.
5. If a result was not executed, use NOT EXECUTED or PENDING.
6. A requirement is not accepted solely because an endpoint returns HTTP 2xx; verify persisted state and downstream behaviour where required.
7. Redact credentials and sensitive payload data from all evidence.

## Known traceability gaps

- Main includes service tests for API-key ownership, authentication, and revoked-key rejection; full rotation-route UAT remains unexecuted.
- Direct tests for webhook creation/deactivation and delivery-history/manual-retry endpoints were not identified on main.
- Main tests cover HMAC, URL validation and pinned HTTP primitives, but not a complete live outbound webhook acceptance flow.
- Retry tests cover policy calculations, not the full worker retry state machine.
- Outbox tests exercise database behaviour with a fake queue; they do not simulate a killed worker and real Redis recovery end to end.
- No UAT execution records or business acceptance evidence were identified.

These are evidence gaps, not proof that the implemented code paths fail.
