# Identity and Authorization Test Matrix

This matrix is the acceptance baseline for the identity and access-control work in IntegrationHub. Existing coverage should be retained; new tests should be added for gaps before changing runtime behavior.

| Area | Scenario | Expected result |
|---|---|---|
| Password authentication | Valid credentials | Access and refresh credentials are issued |
| Password authentication | Wrong password or unknown account | Generic authentication failure; no credential issued |
| Account state | Inactive account with otherwise valid credentials | Authentication denied |
| Access token | Expired, malformed, wrong-signature, or wrong-type token | Request denied |
| Access token | Missing or invalid subject | Request denied |
| Refresh lifecycle | Valid refresh token | Old token revoked and replacement pair issued |
| Refresh lifecycle | Concurrent refresh with same token | At most one request succeeds |
| Refresh lifecycle | Reuse of rotated/revoked token | Request denied; replay signal recorded without exposing token |
| Refresh lifecycle | Logout followed by refresh | Refresh denied |
| API key lifecycle | Valid active key | Resolves only to its bound integration |
| API key lifecycle | Unknown, malformed, revoked, or disabled-integration key | Request denied |
| API key storage | Create or rotate key | Raw secret returned once; only hash and prefix persisted |
| Tenant isolation | Change another tenant's resource ID | No read or mutation; response does not disclose resource existence |
| Authorization | User lacks required role or permission | Denied even when authenticated |
| Authorization | Integration key used on human-only route | Denied |
| Authorization | Human bearer token used on integration-only route | Denied |
| Credential rotation | Old key after rotation/revocation | Denied on subsequent authentication |
| Rate limiting | Repeated login/refresh/key-management attempts | 429 with bounded retry guidance |
| Rate limiting | Redis unavailable on security-sensitive route | Fail closed according to documented policy |
| Audit | Credential create/rotate/revoke | Actor, action, resource type, request ID recorded |
| Logging | Requests contain bearer/API-key/password values | Secret values absent from logs |
| API contract | Missing credential | Stable 401 response envelope |
| API contract | Authenticated but unauthorized | Stable 403 or non-enumerating resource response per route contract |
| Performance | Authenticated request under representative load | p50/p95/p99 captured; no correctness regression |

## Required regression gates

- Run the full Python test suite against PostgreSQL and Redis.
- Run API-key and refresh-token lifecycle tests independently for clear failure diagnosis.
- Run the Java worker Maven verification suite to ensure shared delivery contracts remain unchanged.
- Confirm OpenAPI documents the expected security schemes and protected routes.
- Confirm logs and metrics contain no credentials or unbounded identity labels.

## Benchmark protocol

Record the commit SHA, runtime version, database/cache configuration, concurrency, request mix, warm-up duration, measured duration, and sample count. Report p50, p95, p99, throughput, error rate, and resource limits. Do not publish a latency improvement unless the benchmark can be repeated from a documented command and the raw result is retained.
