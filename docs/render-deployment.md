# Render deployment runbook

The root \`render.yaml\` is a Blueprint for one API service, one background worker, one private Redis Key Value service, and one private Render Postgres database. All services are in Singapore.

## Cost and service model

This Blueprint is designed for a persistent, multi-process deployment—not Render Free:
- API and worker: \`0.5c-512mb\` plans.
- Redis Key Value: \`256mb\` plan with journal/snapshot persistence.
- Postgres: \`0.1c-256mb\` plan.

Render's free web instances, free Key Value and free Postgres have limitations that are not compatible with the full operational profile: a free database expires after 30 days, free Key Value loses in-memory data on restart, and the free tier does not provide the required continuously running background-worker plan. Review the current Render Blueprint specification (Link: https://render.com/docs/blueprint-spec), compute plans (Link: https://render.com/docs/compute-plans), and Free limitations (Link: https://render.com/docs/free) before applying.

## Before applying the Blueprint

1. Push the repository to GitHub and ensure the default branch contains \`render.yaml\`.
2. In Render, choose New → Blueprint and connect the repository.
3. Review each resource and the current price shown in the dashboard. Do not apply until you approve the resources and billing.
4. Prepare three secrets/values for the API service:
   - \`WEBHOOK_ENCRYPTION_KEY\`: a valid Fernet key. Generate locally with \`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"\`.
   - \`METRICS_TOKEN\`: at least 32 random bytes. Generate with \`python -c "import secrets; print(secrets.token_urlsafe(48))"\`.
   - \`CORS_ALLOWED_ORIGINS\`: a JSON array of exact browser origins, for example \`["https://dashboard.example.com"]\`. Do not use wildcard or localhost in production.
5. Render generates \`JWT_SECRET_KEY\`. Postgres and Redis connection strings are injected through service references.
6. Confirm that the web service and worker use the same database, Redis, JWT and webhook encryption settings.

## Deployment and migration sequence

- The API service's \`preDeployCommand\` runs \`alembic upgrade head\` before the new web instance starts. It is available on the paid compute plan in the Blueprint.
- The worker starts with \`python -m app.workers.worker\`.
- Render checks \`/api/v1/health/ready\`. This route returns healthy only when Postgres and Redis are available.
- Confirm both the API and worker are healthy before using the webhook delivery path.

## Post-deploy smoke tests

1. \`GET /api/v1/health/live\` returns \`{"status":"alive"}\`.
2. \`GET /api/v1/health/ready\` returns 200 with Postgres and Redis both marked \`ok\`.
3. Register a test user; login; call \`/auth/me\`; rotate and revoke a test refresh token.
4. Create an integration and verify another user cannot read it.
5. Create an API key; trigger an event with a new \`Idempotency-Key\`.
6. Repeat the same trigger request and verify the same event/delivery records are returned rather than new events.
7. Reuse the key with a changed payload and verify a conflict.
8. Create a controlled HTTPS webhook receiver and verify its HMAC signature over the canonical body.
9. Force the receiver to return 500 and then 200; verify retry attempts share an \`event_id\` and have distinct delivery IDs.
10. Check \`/api/v1/metrics\` using \`X-Metrics-Token\`.

## Secret rotation

See security.md (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/security.md) for the Fernet key-overlap and re-encryption procedure. Never replace the active key before adding the prior key to \`WEBHOOK_ENCRYPTION_KEY_PREVIOUS\`.

## Rollback

Do not assume that rolling back an image should roll back the database. Review the migration's downgrade behaviour and take a backup before any schema downgrade. Prefer a forward fix for a deployed migration. Verify the previous application image remains compatible with the current schema before using Render rollback.

## Free/demo alternative

A demo-only deployment can omit the worker and durable data services, but then it cannot claim the same reliable webhook guarantees. Do not simply switch the plan values to \`free\`: adapt the application and explicitly document that queued jobs, persistence, rate limits and uptime are degraded.
