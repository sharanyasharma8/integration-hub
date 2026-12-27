# IntegrationHub Identity Platform: Project Walkthrough

Use this as a technical walkthrough of the code that exists today. Keep the distinction between implemented behavior and proposed extensions clear.

## One-minute overview

IntegrationHub is a backend platform for third-party integrations and webhook delivery. Its identity layer separates human users from machine integrations. Human users sign in and receive short-lived access JWTs plus rotating refresh tokens. Machine clients use high-entropy API keys scoped to one integration. The API checks ownership before credential management, rate-limits sensitive operations, records audit history, and keeps secrets out of logs. A separate optional Java 21 worker processes webhook deliveries using the same PostgreSQL lease and cryptographic contracts as the Python service.

## Code map

| Concern | Implementation |
|---|---|
| Password hashing and JWT primitives | `app/core/security.py` |
| User authentication and refresh lifecycle | `app/services/auth_service.py` |
| Login, registration, refresh and logout routes | `app/routes/v1/auth.py` |
| Bearer-token and API-key dependencies | `app/core/deps.py` |
| API-key creation, rotation, revocation and authentication | `app/services/api_key_service.py` |
| API-key persistence | `app/models/api_key.py`, `app/repositories/api_key_repository.py` |
| API-key management endpoints | `app/routes/v1/api_keys.py` |
| Security controls and threat model | `docs/security.md` |
| Java delivery worker | `java-worker/` |

## Three decisions worth explaining

### 1. Separate human and machine identities

A user JWT represents a human account. An integration API key represents a machine client and is bound to one integration. This avoids treating an integration secret as if it were a user session and makes ownership checks explicit.

### 2. Store only hashes of long-lived credentials

API keys are generated randomly and only their SHA-256 hashes and display prefixes are persisted. Refresh-token JTIs are also hashed before storage. The raw API key is returned only at creation or rotation. This limits the impact of a database read-only compromise.

### 3. Rotate refresh tokens under a database lock

A refresh request checks the stored token record and revokes it before issuing a replacement. The row lock serializes concurrent refresh attempts so the same refresh credential cannot be used successfully twice.

## Security boundaries to call out

- Authentication does not imply authorization.
- A valid principal must still pass ownership or membership checks for the target resource.
- A machine API key is limited to its bound integration.
- Inactive users and disabled integrations are rejected.
- Secrets must not appear in request logs, audit metadata, or metric labels.
- Webhook delivery is at least once; receivers deduplicate using the stable event ID.

## Known gaps and next engineering slice

The current implementation uses application-issued JWTs and integration-scoped API keys. It is not a complete OAuth 2.0 Authorization Server or OpenID Connect Provider. The next project change should formalize least-privilege permissions for machine credentials, define a backwards-compatible default for existing keys, enforce permissions at service boundaries, and test tenant isolation and revocation. A later standards-based OAuth2/OIDC extension should use established Spring Security libraries rather than custom protocol code.

## Interview questions to rehearse

1. Why use short-lived access tokens and rotating refresh tokens?
2. What does the row lock prevent during concurrent refresh?
3. Why hash API keys rather than encrypt them?
4. How do you prevent an IDOR/BOLA issue when a caller changes an integration ID?
5. What are the latency and revocation trade-offs of caching authorization decisions?
6. How would you move from shared-secret JWT signing to asymmetric signing and JWKS?
7. How would you measure p50, p95 and p99 latency without weakening security?

## Honest scope statement

The repository has automated tests and CI for its existing implementation. It has not been independently penetration-tested, formally certified, or demonstrated at PayPal's traffic scale. Any performance claims must come from a reproducible benchmark, not an estimate.
