# IntegrationHub

**A backend API platform for managing third-party integrations, API keys, and webhook delivery — built as a portfolio project demonstrating production backend engineering practices.**

Not a CRUD tutorial. IntegrationHub models a realistic internal platform: users register integrations, issue scoped machine credentials (API keys) for those integrations, and subscribe webhooks to events — with asynchronous, retrying, HMAC-signed delivery and a full audit trail.

---

## Tech Stack

- **Python 3.12**, **FastAPI**
- **PostgreSQL** via **SQLAlchemy 2.0** (ORM) + **Alembic** (migrations)
- **Redis** — response caching + **RQ** background job queue
- **JWT** access/refresh auth (with server-side revocation) + **API key** auth (SHA-256 hashed, shown once)
- **Docker** / **docker-compose** (4 services: api, worker, postgres, redis)
- **OpenAPI/Swagger** auto-generated docs at `/docs`

---

## Architecture

### Layered request flow

```
routes/  →  services/  →  repositories/  →  models/
   ↓             ↓
schemas/    core/ · utils/ · middleware/
```

- **`routes/`** — HTTP only: parse request, call one service method, return a response schema. Zero business logic.
- **`services/`** — business rules (rotate a key, retry a delivery, enable an integration). Framework-agnostic; raises domain exceptions, never `HTTPException`.
- **`repositories/`** — all SQLAlchemy queries. Ownership scoping (`WHERE owner_id = ...`) lives here, at the query level, not as an afterthought check in Python.
- **`models/`** — ORM table definitions, one file per entity.
- **`schemas/`** — Pydantic request/response contracts, deliberately decoupled from ORM shape (e.g. `APIKeyResponse` never carries a raw secret; only `APIKeyCreatedResponse` does, and only once).
- **`core/`** — config, DB engine/session, Redis client, JWT/hashing, shared auth dependencies.
- **`middleware/`** — request logging (structured JSON, request-id correlation) and a single global exception handler mapping the domain exception hierarchy to consistent HTTP responses.
- **`workers/`** — a separate process (own container) consuming an RQ queue to deliver webhooks asynchronously, with exponential-backoff retries.

### System diagram

```mermaid
flowchart TB
    subgraph Clients
        User[Human User<br/>Dashboard/API]
        ExtSystem[External System<br/>Integration acting via API Key]
        Receiver[Third-Party Webhook<br/>Receiver Endpoint]
    end

    subgraph API["FastAPI App (api container)"]
        MW[Request Logging +<br/>Exception Handling Middleware]
        Routes[routes/v1 *]
        Services[services/*]
        Repos[repositories/*]
    end

    subgraph Data
        PG[(PostgreSQL)]
        Redis[(Redis<br/>cache + queue)]
    end

    subgraph Worker["Worker Process (worker container)"]
        RQWorker[RQ Worker]
        Job[deliver_webhook job<br/>HMAC sign + HTTP POST +<br/>backoff retry scheduling]
    end

    User -->|JWT Bearer| MW
    ExtSystem -->|X-API-Key| MW
    MW --> Routes --> Services --> Repos --> PG
    Services -->|cache get/set/invalidate| Redis
    Services -->|enqueue delivery job| Redis
    Redis -->|pop job| RQWorker --> Job
    Job -->|read/write delivery rows| PG
    Job -->|signed POST| Receiver
    Job -->|enqueue retry, delayed| Redis
```

### Entity-relationship diagram

```mermaid
erDiagram
    USER ||--o{ INTEGRATION : owns
    USER ||--o{ REFRESH_TOKEN : has
    INTEGRATION ||--o{ API_KEY : has
    INTEGRATION ||--o{ WEBHOOK : has
    WEBHOOK ||--o{ WEBHOOK_DELIVERY : logs

    USER {
        uuid id PK
        string email
        string hashed_password
        string full_name
        bool is_active
    }
    REFRESH_TOKEN {
        uuid id PK
        uuid user_id FK
        string token_hash
        bool revoked
        datetime expires_at
    }
    INTEGRATION {
        uuid id PK
        uuid owner_id FK
        string name
        string description
        bool is_enabled
    }
    API_KEY {
        uuid id PK
        uuid integration_id FK
        string key_hash
        string key_prefix
        string name
        bool is_active
        datetime last_used_at
        datetime revoked_at
    }
    WEBHOOK {
        uuid id PK
        uuid integration_id FK
        string target_url
        string event_type
        string signing_secret
        bool is_active
    }
    WEBHOOK_DELIVERY {
        uuid id PK
        uuid webhook_id FK
        string event_type
        json payload
        enum status
        int attempt_number
        int response_status_code
        int duration_ms
        datetime next_retry_at
    }
```

---

## Key design decisions

- **API keys are scoped to Integrations, not Users.** A credential should be scoped to what it's allowed to act as, not merely who created it — disabling an Integration immediately invalidates its ability to authenticate and to receive webhook events.
- **Refresh tokens are persisted (hashed), not purely stateless.** This makes logout and revocation real: deleting/marking a row kills a session immediately, which a stateless-only JWT design cannot do. Refresh rotates the token on every use.
- **Webhook delivery never happens inside the request/response cycle.** `POST /events/trigger` enqueues one job per subscribed webhook and returns immediately (`202 Accepted`). A slow or dead customer endpoint cannot slow down or fail the triggering API call.
- **Each retry is a separate delivery-attempt row.** An attempt's status is updated as it progresses; retries create new rows, and deleting a webhook deactivates it instead of cascading away its delivery history.
- **RQ over Celery.** For this project's scope, RQ gives the same core competencies (queueing, retries, delayed jobs, dedicated worker processes) with far less operational overhead than Celery's broker/backend configuration. A real growth-stage decision, stated explicitly rather than hidden.
- **A global exception handler, not per-route try/except.** Services raise a typed exception hierarchy (`IntegrationNotFoundError`, `InvalidAPIKeyError`, etc.); routes stay clean; every error response has the same `{"error": {"code", "message"}}` shape.

---

## Running locally

```bash
cp .env.example .env
# edit .env — at minimum, set a real JWT_SECRET_KEY:
python3 -c "import secrets; print(secrets.token_urlsafe(64))"

docker-compose up --build
```

This starts Postgres, Redis, the API (running Alembic migrations on boot), and the RQ worker.

- API: http://localhost:8000
- Swagger UI: http://localhost:8000/docs
- ReDoc: http://localhost:8000/redoc
- Health check: http://localhost:8000/api/v1/health

### Running without Docker

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt

# Postgres and Redis must be running locally and match your .env
alembic upgrade head
uvicorn app.main:app --reload

# in a second terminal, start the worker:
python -m app.workers.worker
```

---

## API summary

| Area | Endpoints |
|---|---|
| Auth | `POST /auth/register`, `/login`, `/refresh`, `/logout`, `GET /auth/me` |
| Integrations | `POST/GET /integrations`, `GET/PATCH/DELETE /integrations/{id}`, `POST /integrations/{id}/enable`, `/disable` |
| API Keys | `POST/GET /integrations/{id}/api-keys`, `POST /integrations/{id}/api-keys/{key_id}/rotate`, `DELETE .../{key_id}` |
| Webhooks | `POST/GET /integrations/{id}/webhooks`, `DELETE .../{webhook_id}`, `GET .../{webhook_id}/deliveries`, `POST .../{delivery_id}/retry` |
| Events (machine, API-key auth) | `POST /events/trigger` |
| Ops | `GET /health` |

Full request/response schemas are always current at `/docs` — generated directly from the Pydantic models, never hand-maintained separately.

---

## Tests and CI

Run the offline regression suite from the repository root:

```bash
pip install -r requirements-dev.txt
PYTHONPATH=. pytest -q
```

GitHub Actions runs this suite on pushes and pull requests to `main`. The tests cover webhook URL restrictions, canonical HMAC serialization, and bcrypt password-length validation. The workflow does not require live Postgres, Redis, or outbound webhook targets.

## What's deliberately out of scope

- No rate limiting middleware (Redis is already available to back a future addition).
- No multi-tenant "organization" concept above User — every Integration belongs to exactly one User.
- Webhook URL validation checks DNS results immediately before delivery and disables redirects, but a connection-level DNS pin is not implemented; deployers should still enforce outbound network egress restrictions.
