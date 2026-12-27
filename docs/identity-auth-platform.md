# Identity and Authorization Platform

## Purpose

This document describes the identity and access-control capabilities in IntegrationHub and the next implementation slice that strengthens them. The goal is to make authentication, authorization, credential lifecycle, and request enforcement explicit and testable without introducing a second application or replacing the existing API.

## Current implementation

The repository already separates human and machine identities:

- Human users authenticate with email and password and receive short-lived access JWTs plus refresh JWTs.
- Refresh-token identifiers are stored as SHA-256 hashes. Refresh rotates the token under a database row lock; logout revokes the stored refresh token.
- Machine clients authenticate with integration-scoped API keys. Only hashes and short identifying prefixes are stored; raw credentials are returned only at creation or rotation.
- Integration ownership is checked before credential creation and management.
- Project and integration operations apply role and ownership checks at the service boundary.
- Sensitive authentication operations are rate-limited.
- Security-relevant actions are recorded in audit history.
- The optional Java 21/Spring Boot delivery worker shares the same PostgreSQL delivery contract and lease-fencing rules as the Python worker.

These are implemented capabilities, not claims of an external OAuth provider, OpenID Connect provider, or production identity service.

## Identity model

| Principal | Credential | Scope of authority |
|---|---|---|
| Human user | Access JWT + rotating refresh JWT | User account and explicitly authorized resources |
| Integration client | Integration API key | One integration and its enabled capabilities |
| Webhook receiver | HMAC signature + stable event ID | Verification of a specific outbound event |

A credential authenticates a principal. It does not, by itself, authorize every resource operation. Every request must pass both identity validation and resource-level authorization.

## Request authorization flow

1. Parse the credential from the expected transport location.
2. Validate its cryptographic or stored-hash representation.
3. Validate lifecycle state: expiry, revocation, account activity, and integration status.
4. Resolve the principal from trusted server-side state.
5. Check the requested action against the principal's permissions.
6. Check resource ownership or membership using the resource identifier and principal identity in the same query/service operation.
7. Emit a structured audit event for security-relevant mutations.
8. Return a consistent denial response without leaking whether another tenant's resource exists.

## Authorization model

Machine API keys now carry an explicit scope list. New keys default to `events:trigger`, and the event-trigger route checks that scope before invoking the webhook service. Unknown scopes are rejected at request validation and service boundaries. Key rotation preserves the original scope set. The migration assigns existing keys `events:trigger`, which preserves their only currently supported machine-key operation while making the permission explicit.

The next implementation slice can add further named permissions (for example, `integration:read`, `integration:write`, `webhook:deliver`, `credential:rotate`) as corresponding machine-key routes are introduced. Permissions are evaluated alongside principal type and resource ownership.

Important invariants:

- A user from one tenant cannot infer or mutate another tenant's resources by changing an identifier.
- An integration API key cannot be used as a human user credential.
- A revoked, expired, disabled, or rotated credential cannot regain access.
- Missing permissions result in denial; authorization must fail closed.
- A role grants only the actions explicitly mapped to it.
- Credential rotation must not expose the replacement secret in logs or subsequent reads.

## Token and credential lifecycle

### Human sessions

- Access tokens remain short-lived.
- Refresh tokens remain one-time-use credentials with rotation.
- Reuse of a revoked refresh token should be treated as a possible replay signal and covered by tests.
- Logout revokes the presented refresh token.
- Deactivated users are rejected even when a previously issued access token has not yet expired.

### Machine credentials

- API keys are generated from cryptographically secure randomness.
- Only a one-way hash and display prefix are persisted.
- Keys are bound to one integration.
- Rotation creates a new secret; the raw value is returned once.
- Revocation is immediate for subsequent authentication checks.
- Keys should gain explicit, least-privilege permission sets in a backwards-compatible migration before any default permission changes.

## OAuth 2.0 / OIDC boundary

IntegrationHub currently uses application-issued JWTs and integration-scoped API keys. It does not currently claim to implement a complete OAuth 2.0 Authorization Server or OpenID Connect Provider.

A future standards-based extension should prefer established Spring Security / OAuth2 libraries and standard flows over custom cryptography. The first compatible step is to formalize resource-server validation and permission semantics; a separate authorization-server rollout would require its own threat model, key-management design, client registration lifecycle, consent model, discovery/JWKS contract, and interoperability tests.

## Abuse resistance and reliability

- Apply rate limits to login, registration, refresh, credential creation, and credential rotation.
- Keep rate-limit counters atomic and define fail-closed behavior for security-sensitive endpoints.
- Redact bearer tokens, API keys, passwords, refresh tokens, and signing secrets from logs.
- Use generic authentication failures where detailed errors would enable account or credential enumeration.
- Preserve request IDs across API, database audit records, and asynchronous work.
- Do not log request bodies by default on authentication or credential-management routes.

## Observability

Track authentication and authorization outcomes without recording secrets:

- authentication success/failure by credential class and reason category;
- authorization denials by action and resource type;
- refresh rotation and replay detection counts;
- API-key creation, rotation, revocation, and last-used timestamps;
- rate-limit rejections;
- latency percentiles for authentication and authorization checks.

Metrics must use bounded labels. Never use user IDs, email addresses, raw tokens, API keys, or resource IDs as metric labels.

## Performance and scale considerations

The hot path should avoid unnecessary remote calls. Validate signed access tokens locally, then use narrowly scoped database reads for account state and resource authorization. Cache only data whose revocation and invalidation semantics are explicit. Measure p50, p95, and p99 latency before adding caching; correctness and revocation behavior take priority over a small latency improvement.

For future high-volume deployments, evaluate key rotation and asymmetric signing (with published JWKS) as a separately reviewed migration. Do not silently change the existing HS256 token contract.

## Security test requirements

See [Identity and authorization test matrix](identity-auth-test-matrix.md). Tests must cover valid and invalid credentials, expiry, revocation, replay, tenant isolation, privilege escalation, rate limiting, and audit redaction.

## Non-goals

- This design does not claim PayPal affiliation or production-scale traffic.
- This design does not implement custom passwordless, passkey, MFA, or cryptographic protocols.
- This design does not promise exactly-once event delivery.
- This design does not enable the Java worker or change the deployed worker topology.
