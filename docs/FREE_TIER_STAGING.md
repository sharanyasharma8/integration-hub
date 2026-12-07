# Free-tier staging deployment

This configuration is a **demo/staging deployment only**. It is designed to stay within Render's Free service plans and uses a separate free PostgreSQL project from Neon so it does not reuse another application's Render Postgres database.

## Free-only topology

- One Render Free web service runs FastAPI and the existing Python/RQ worker together in a small process supervisor.
- One Render Free Key Value instance provides Redis/RQ transport.
- PostgreSQL is supplied by a separate Neon Free project. Render permits only one active Free Postgres database per workspace, and this workspace already uses that allowance for another application.
- The Render Blueprint does not create or upgrade any paid resource.

## Required dashboard configuration

Set these variables for the web service before its first successful deploy:

- `DATABASE_URL`: the Neon connection string (use the pooled connection string only if it is compatible with your SQLAlchemy transaction pattern; otherwise use the direct connection string).
- `WEBHOOK_ENCRYPTION_KEY`: a valid Fernet key generated locally with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.

Render generates the JWT and metrics secrets. Keep the Fernet key stable across redeploys so previously encrypted webhook secrets remain decryptable. Do not commit it to Git or paste it into a public issue.

## Free-tier behavior and trade-offs

- Render Free web services spin down after 15 minutes without inbound traffic and can take about a minute to wake. The co-located worker also stops during spin-down; queued webhook delivery is therefore best-effort and may be delayed.
- The free Render Key Value plan has 25 MB RAM and is in-memory only. A restart clears Redis/RQ jobs. The PostgreSQL outbox remains the source of truth and can republish stale queue entries after the configured lease/recovery interval, but processing is not continuous.
- Render Free Postgres is intentionally not used here. Its single active instance per workspace is already allocated to another project; Free Postgres also expires 30 days after creation and has a 1 GB storage cap.
- Neon Free provides 1 GB storage per project and 100 compute-hours per month; compute scales to zero after inactivity. Exhausting compute or network-transfer quotas suspends connections until the monthly reset.
- Render's free web-service hours, build minutes, and bandwidth are workspace-level quotas. Reaching included limits can suspend services/builds for the remainder of the period.
- This deployment is not suitable for production, uptime commitments, high-volume webhook processing, or durable queue guarantees.

## Startup

The Docker service runs `python -m app.free_tier`. It applies Alembic migrations before starting the API and RQ worker, supervises both child processes, and forwards shutdown signals to them. No separate paid or free Background Worker service is created because Render does not offer a Free plan for that service type.

## Verification checklist

1. Confirm the API health/readiness endpoints.
2. Confirm the RQ worker and outbox dispatcher start in the same web-service logs.
3. Send a test webhook to a controlled HTTPS receiver.
4. Verify successful, retryable, and permanent-failure outcomes and confirm retries retain the stable event ID.
5. Restart the free Key Value instance only in a test window and verify the outbox dispatcher recovers unqueued pending deliveries.
6. Re-test readiness after the Neon database wakes from scale-to-zero.

Do not describe a successful CI build as live webhook validation. Record staging results only after observing real receiver requests and delivery-attempt rows.
