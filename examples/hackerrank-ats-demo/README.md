# HackerRank → ATS Integration Demo

A runnable reference integration between HackerRank for Work and an applicant tracking system (ATS), using IntegrationHub as the integration layer.

The demo has two directions:

- **HackerRank → ATS:** Read tests and candidate attempt status from the live HackerRank for Work v4 API, then publish assessment updates through IntegrationHub's authenticated event endpoint. IntegrationHub delivers signed webhooks to the mock ATS.
- **ATS → HackerRank:** The API client also supports inviting a candidate to a test. Invitation email delivery is opt-in.

The mock ATS remains local and uses synthetic data. Live HackerRank access requires an organisation's authorised HackerRank for Work credentials.

## Architecture

```text
HackerRank for Work v4
  | OAuth client credentials or API key
  | GET /tests
  | GET /tests/{test_id}/candidates
  v
sync_assessments.py
  | normalise candidate status
  | deterministic idempotency key
  v
IntegrationHub
  | POST /api/v1/events/trigger
  | durable outbox + Redis/RQ
  | HMAC-SHA256 signed webhook
  v
mock_ats.py
  | verify signature + deduplicate event ID
  v
Candidate assessment record
```

## Prerequisites

- Python 3.12
- A running IntegrationHub instance
- An IntegrationHub integration, API key and webhook configured for `assessment.result`
- A HackerRank for Work organisation with API access
- `resources:read` scope to list tests and candidates
- `resources:write` scope to invite candidates

The HackerRank API recommends no more than 10 requests per second. The client paginates at up to 100 records per request and retries read-only GET requests on rate limits and transient server errors. It does not automatically retry invitation POST requests because a timed-out write may already have succeeded.

## 1. Configure HackerRank credentials

Use OAuth client credentials for the ATS integration. HackerRank's API overview cautions against using a user's personal API token for ATS integrations. API-key support in this demo is retained for manual development/testing only where the organisation permits it.

### OAuth client credentials

Create an OAuth client in HackerRank for Work under Settings → Authentication. Select the required scopes and set:

```bash
export HACKERRANK_CLIENT_ID='your-client-id'
export HACKERRANK_CLIENT_SECRET='your-client-secret'
```

The client obtains and caches a short-lived access token from HackerRank's integration OAuth token endpoint.

### API key

Create an API key in HackerRank for Work under Settings → API:

```bash
export HACKERRANK_API_KEY='your-api-key'
```

Do not commit credentials. Do not use a personal API token as the production ATS integration credential; use an organisation-managed OAuth client with least-privilege scopes.

## 2. Preview the ATS dashboard

You can run the browser dashboard without HackerRank credentials, an IntegrationHub instance, or a webhook secret:

```bash
ATS_DEMO_SEED=1 python examples/hackerrank-ats-demo/mock_ats.py
```

Open [http://localhost:8090](http://localhost:8090) to see four fictional candidate records. The dashboard refreshes automatically and supports candidate and assessment search. This mode is for a quick product walkthrough; it does not receive webhook events.

## 3. Configure IntegrationHub and the mock ATS

Set the IntegrationHub credentials:

```bash
export INTEGRATIONHUB_URL='http://localhost:8000'
export INTEGRATIONHUB_API_KEY='your-integrationhub-api-key'
```

Create an IntegrationHub webhook for `assessment.result`. Set the signing secret returned by IntegrationHub and start the receiver:

```bash
export ATS_WEBHOOK_SECRET='your-webhook-signing-secret'
# Optional: preload fictional candidates to preview the dashboard.
export ATS_DEMO_SEED=1
python examples/hackerrank-ats-demo/mock_ats.py
```

The receiver listens on port 8090. Open `http://localhost:8090` for the live ATS dashboard, which refreshes candidate results every five seconds and supports filtering by candidate, email, assessment, status, or event ID. Set `ATS_DEMO_SEED=1` to preload four fictional candidate records for a quick visual preview without connecting either API. The `/health` endpoint reports receiver availability and `/candidates` returns the current records as JSON. The receiver verifies the exact raw request body with HMAC-SHA256 and deduplicates deliveries by event ID. Its in-memory store is for local demonstration only.

## 4. Preview a live assessment sync

The sync command is read-only by default. It lists active tests, retrieves each test's candidate attempts, maps HackerRank status codes `-1`, `0`, `1` and `7` to invited, in-progress, completed-but-report-pending and completed-with-report-ready, and prints the events it would publish:

```bash
python examples/hackerrank-ats-demo/sync_assessments.py
```

To inspect one test only:

```bash
python examples/hackerrank-ats-demo/sync_assessments.py --test-id 412345
```

## 5. Publish assessment updates

After reviewing the preview, explicitly opt in to publishing:

```bash
python examples/hackerrank-ats-demo/sync_assessments.py --test-id 412345 --send
```

Each event carries the HackerRank test ID, candidate ID, email when available, status code, score when available, and attempt end time. A deterministic idempotency key is derived from the attempt snapshot, so repeating the same sync does not create duplicate IntegrationHub events.

Verify the ATS record:

```bash
curl http://localhost:8090/candidates
```

## 6. Invite a candidate

The client exposes `invite_candidate` for the HackerRank `POST /tests/{test_id}/candidates` operation. Email delivery defaults to `false`; callers must explicitly pass `send_email=True` to ask HackerRank to email the candidate.

A minimal Python example:

```python
import os
from hackerrank_client import HackerRankClient

with HackerRankClient(api_key=os.environ["HACKERRANK_API_KEY"]) as client:
    invitation = client.invite_candidate(
        "412345",
        email="candidate@example.test",
        full_name="Example Candidate",
        send_email=False,
    )
    print(invitation["id"], invitation["test_link"])
```

Do not invite real candidates from a demo account without the organisation's approval.

## 7. Local mock-only mode

The existing `send_assessment.py` script can publish a synthetic assessment event without HackerRank credentials. It is useful for testing IntegrationHub webhook delivery independently from the live API.

## Tests

Run the mock ATS and HackerRank client tests:

```bash
python examples/hackerrank-ats-demo/test_mock_ats.py
python -m pytest -q examples/hackerrank-ats-demo
```

The HackerRank client tests use HTTPX mock transport. They cover API-key authentication, OAuth token reuse, pagination, GET retry behaviour, no automatic retries for invitation writes, and the opt-in email flag.

## API references

- [HackerRank for Work API v4](https://www.hackerrank.com/work/apidocs/v4)
- [HackerRank OAuth authentication](https://support.hackerrank.com/articles/1648801566-authenticate-hackerrank-api-requests-with-oauth)
- [HackerRank API overview and rate limits](https://support.hackerrank.com/articles/2067417637-api-overview)

## Security and operational boundaries

- Keep HackerRank credentials in environment variables or a managed secret store; never commit them.
- Use `resources:read` for sync-only access and add `resources:write` only when candidate invitations are needed.
- Only GET requests are retried automatically. Invitation writes are not retried because the remote outcome may be ambiguous after a timeout.
- The mock ATS stores candidate records and seen event IDs in memory. It is not a production ATS and must not receive real candidate data.
- A live end-to-end run requires authorised HackerRank for Work credentials. Mock transport tests do not claim live account connectivity.


## ATS-to-HackerRank candidate invitation

The `invite_candidate.py` command demonstrates the reverse direction: take an application from an ATS and invite its candidate to a HackerRank test. It stores the ATS application ID in HackerRank's `invite_metadata` field so the records can be reconciled later.

Preview is the default, creates no invitation, and can be run without API credentials:

```bash
python examples/hackerrank-ats-demo/invite_candidate.py \
  --test-id 412345 \
  --email candidate@example.test \
  --name "Example Candidate" \
  --ats-application-id APP-42 \
  --result-url https://ats.example.test/hackerrank/results \
  --accept-result-updates
```

The optional result URL configures HackerRank to send the report-ready result to the ATS callback endpoint. The mock ATS now implements `POST /webhooks/hackerrank/results` and supports the documented `bearer_token` and `basic_auth` authentication modes. Configure the receiver with one of these options before exposing it over HTTPS:

```bash
# Bearer-token mode (recommended)
export HACKERRANK_WEBHOOK_TOKEN='a-long-random-secret'

# Or basic-auth mode
export HACKERRANK_WEBHOOK_USERNAME='ats-callback'
export HACKERRANK_WEBHOOK_PASSWORD='a-long-random-password'
```

Configure the same credential with HackerRank's `webhook_authentication` field when creating/updating the test candidate. For bearer mode use `{"type":"bearer_token","data":{"token":"..."}}`; for basic mode use `{"type":"basic_auth","data":{"username":"...","password":"..."}}`. Keep the credential in a secret manager or environment variable; never put it in source control or a URL. The callback endpoint requires HTTPS in any non-local deployment.

The receiver limits request bodies to 1 MiB, validates authentication before parsing, rejects malformed or unidentifiable results, and deduplicates identical deliveries using a SHA-256 payload fingerprint. Later callbacks with changed scores are accepted as updates. It stores only candidate identity, assessment status, scores, timestamps and a small allowlist of report-summary fields; it does not retain raw submissions or integrity evidence. The dashboard record is keyed by test and candidate so one candidate's different assessments do not overwrite each other. The in-memory store remains a local demo, not production storage. The `--accept-result-updates` flag asks HackerRank to send subsequent result changes as well.

After reviewing the preview, pass `--confirm` to create the invitation. HackerRank email delivery remains off unless `--send-email` is also supplied:

```bash
python examples/hackerrank-ats-demo/invite_candidate.py \
  --test-id 412345 \
  --email candidate@example.test \
  --name "Example Candidate" \
  --ats-application-id APP-42 \
  --result-url https://ats.example.test/hackerrank/results \
  --accept-result-updates \
  --confirm
```

The workflow first creates the invitation, then updates the resulting test-candidate record with `invite_metadata.ats_application_id`. If that second request fails, the command reports that the candidate was invited but the ATS link could not be saved; it does not silently create another invitation.

## Detailed result synchronisation

The sync command can optionally fetch a candidate's detailed result after HackerRank reports status `7` (completed with report ready):

```bash
python examples/hackerrank-ats-demo/sync_assessments.py \
  --test-id 412345 \
  --include-report-details
```

The optional summary is deliberately restricted to code quality score/grade and skill/section score breakdowns when those fields are enabled for the assessment. Raw code submissions, plagiarism evidence and proctoring/integrity flags are not copied into the ATS event. Add `--send` only after reviewing the preview to publish these events.

The API client also supports candidate search, individual candidate retrieval, report PDF download URLs, and candidate updates. Candidate updates can store ATS metadata, move the candidate to an ATS pipeline stage, and configure a result-ready callback URL. Configure callback authentication only with a scheme and credential supported by your HackerRank account's API schema.


## Complete local result-callback walkthrough

This walkthrough exercises the browser dashboard and the authenticated HackerRank result callback without an IntegrationHub deployment or HackerRank credentials. It uses fictional data only.

In terminal 1, start the ATS receiver with a local callback secret and seeded candidates:

```bash
HACKERRANK_WEBHOOK_TOKEN='local-demo-secret' ATS_DEMO_SEED=1 \
  python examples/hackerrank-ats-demo/mock_ats.py
```

The mock ATS persists candidate snapshots and processed event IDs in SQLite, so records and duplicate-delivery protection survive a receiver restart. The default database is `~/.cache/integration-hub/hackerrank-ats-demo.sqlite3`; set `ATS_DB_PATH` to choose another location. Seed data is synthetic and is upserted without clearing existing records.

Open [http://localhost:8090](http://localhost:8090). Find Jordan Patel (`demo-1043`), whose assessment is `assessment-backend`.

In terminal 2, post a synthetic report-ready result:

```bash
curl -i http://localhost:8090/webhooks/hackerrank/results \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer local-demo-secret' \
  -d '{
    "id": "demo-1043",
    "full_name": "Jordan Patel",
    "email": "jordan.patel@example.test",
    "status": 7,
    "score": 94,
    "percentage_score": 94,
    "test": {"id": "assessment-backend", "name": "Backend Screen"},
    "code_quality_grade": "A"
  }'
```

The dashboard refreshes and updates Jordan's existing assessment row with the completed status and score. Verify the stored record:

```bash
curl -s http://localhost:8090/candidates
```

Send the identical request again to verify duplicate delivery is ignored. Change the score and resend it to verify a later result update replaces the previous score. An incorrect bearer token returns `401` and does not change the dashboard.

This local walkthrough validates the callback-to-dashboard path. The separate client tests exercise HackerRank invitation requests and ATS metadata updates with mocked HTTP responses. A real invitation and live callback from HackerRank still require organisation-authorised HackerRank for Work credentials and a publicly reachable HTTPS callback URL; this demo does not claim live account connectivity.
