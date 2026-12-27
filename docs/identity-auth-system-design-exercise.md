# Low-Latency Identity and Authorization Service: Design Exercise

## Problem

Design a service that answers two separate questions for an API request:

1. Authentication: which principal is presenting this credential?
2. Authorization: may that principal perform this action on this resource?

The service must support human users and machine clients, enforce tenant boundaries, revoke credentials, and provide useful audit evidence without placing a database lookup on every hot-path request unnecessarily.

## Functional requirements

- Validate access tokens and machine credentials.
- Enforce action-level permissions and resource ownership.
- Support access-token expiry and refresh-token rotation.
- Support machine-key creation, rotation, and revocation.
- Rate-limit credential and login endpoints.
- Record security-relevant decisions without logging secrets.

## Non-functional requirements

- Low and predictable authorization latency.
- Fail-closed behavior for invalid credentials and unknown permissions.
- Strong tenant isolation.
- High availability without weakening revocation guarantees.
- Bounded metrics and structured logs.

## High-level components

- API gateway / service middleware: extracts credentials, assigns request IDs, applies coarse rate limits.
- Token validation: verifies signature, issuer, audience, expiry, and token type.
- Principal resolver: maps validated subject to an active user or integration.
- Policy evaluator: checks action permissions and tenant/resource ownership.
- Credential store: persists refresh-token hashes and machine-key hashes.
- Audit pipeline: records actor, action, resource type, decision, and request ID.
- Metrics: records latency and bounded outcome categories.

## Request flow

1. Reject malformed or missing credentials before business logic.
2. Validate the credential and its lifecycle state.
3. Resolve the principal and tenant from trusted claims or server-side records.
4. Evaluate the required action against the principal's permission set.
5. Apply resource ownership or membership checks in the same service boundary as the operation.
6. Execute the operation only after authorization succeeds.
7. Emit an audit event for security-relevant changes.

Authentication success must never be treated as authorization success.

## Token design

An access token should be short-lived and contain only the claims required by resource servers: subject, issuer, audience, issued-at, expiry, token identifier where needed, and bounded scope/permission claims. Refresh credentials should be opaque to application logic where possible, stored only as hashes, rotated on use, and revocable.

For a future multi-service deployment, asymmetric signing and JWKS can reduce shared-secret distribution. That is a migration, not a silent change: define key IDs, overlap windows, issuer/audience validation, rotation, and rollback first.

## Authorization model

Use explicit permissions such as `integration:read`, `integration:write`, `webhook:manage`, and `credential:rotate`. Map roles to permissions in one policy layer. Then apply resource-level checks so a valid permission cannot cross tenant boundaries.

Do not rely only on a client-supplied tenant ID. Derive tenant context from the authenticated principal and verify resource ownership server-side.

## Revocation and caching trade-offs

- Local JWT signature validation is fast but does not immediately reflect account deactivation or token revocation.
- A database lookup on every request improves freshness but adds latency and database load.
- A short-lived cache can reduce repeated reads, but requires explicit invalidation or a bounded stale-authorization window.
- High-risk actions can use stronger freshness checks than low-risk reads.
- If the revocation or policy store is unavailable, fail closed for credential mutation and sensitive operations; define any read-only degraded mode explicitly.

State the consistency requirement before choosing a cache. Never claim immediate revocation if cached authorization data can remain valid.

## Abuse and failure cases

- Refresh-token replay: revoke the token family or session according to the documented policy and emit a security event.
- API-key leakage: revoke or rotate the key, identify its integration, and inspect recent use without exposing the secret.
- Cross-tenant identifier substitution: deny the request without leaking whether the foreign resource exists.
- Redis outage: apply the documented fail-closed rate-limit behavior on sensitive routes.
- Audit pipeline outage: preserve critical audit events durably or block sensitive mutations according to the risk model.
- Clock skew: use a defined tolerance and consistent UTC handling for token expiry.
- Key rotation: accept old and new verification keys only during an explicit overlap period.

## Performance plan

Benchmark the complete request path, not just JWT decoding. Include database lookups, policy evaluation, cache hits/misses, audit writes, and realistic concurrency. Report p50, p95, p99, throughput, error rate, and test environment. Compare before/after only with the same request mix and configuration.

## Testing strategy

- Unit tests for claim validation, permission mapping, and policy decisions.
- Integration tests for refresh rotation, revocation, tenant isolation, and audit writes.
- Concurrency tests for simultaneous refresh attempts and credential rotation.
- Negative tests for expired, malformed, wrong-audience, and revoked credentials.
- Load tests for hot-path latency and rate-limit behavior.
- Regression tests ensuring machine credentials cannot access human-only endpoints and vice versa.

## Design trade-offs to explain

1. JWT versus opaque access tokens.
2. Local validation versus online introspection.
3. Role-based access control versus permission/scope-based checks.
4. Cache freshness versus latency and availability.
5. Fail-open versus fail-closed rate limiting.
6. Synchronous audit writes versus a transactional outbox.

## Honest project mapping

IntegrationHub already contains human JWT authentication, refresh-token rotation and revocation, integration-scoped API keys, ownership checks, rate limiting, audit history, and an optional Java 21 worker. The design above describes the next architectural questions and the reasoning to demonstrate; it does not claim that every proposed capability is already implemented or that the project runs at PayPal scale.
