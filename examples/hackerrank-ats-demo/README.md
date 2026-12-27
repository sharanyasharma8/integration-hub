# HackerRank → ATS Integration Demo

A small, runnable reference integration that sends assessment lifecycle events through IntegrationHub and receives signed webhooks in a mock Applicant Tracking System (ATS).

The demo focuses on the integration work an implementation engineer needs to get right:

- Publishing candidate assessment events through an authenticated API.
- Using an idempotency key when publishing an event.
- Receiving HMAC-SHA256 signed webhooks.
- Rejecting invalid signatures.
- Deduplicating repeated deliveries using the stable event ID.
- Updating a candidate's assessment status in the mock ATS.

This is a local reference implementation. It does not call HackerRank's production API or connect to a real ATS.

## Architecture

```text
HackerRank event (simulated)
        |
        v
send_assessment.py
        |
        | POST /api/v1/events/trigger
        | X-API-Key + Idempotency-Key
        v
IntegrationHub
        |
        | signed webhook
        | X-IntegrationHub-Signature
        | X-IntegrationHub-Event-ID
        v
mock_ats.py
        |
        v
Candidate assessment status
```

## Prerequisites

- Python 3.12
- A running IntegrationHub instance (see the repository's main README)
- An IntegrationHub integration and API key
- A public HTTPS URL for the mock receiver if your IntegrationHub deployment blocks private webhook destinations

## 1. Start the mock ATS

Set the signing secret returned once when you create the IntegrationHub webhook:

```bash
export ATS_WEBHOOK_SECRET='paste-the-webhook-signing-secret-here'
python examples/hackerrank-ats-demo/mock_ats.py
```

The receiver listens on port 8090. Check it:

```bash
curl http://localhost:8090/health
```

If IntegrationHub is running locally and permits private webhook targets in your development configuration, register:

- Target URL: `http://host.docker.internal:8090/webhooks/assessments` (Docker Desktop) or a reachable host URL
- Event type: `assessment.result`

For deployments that enforce public destinations, expose port 8090 through a trusted HTTPS tunnel and register the tunnel URL ending in `/webhooks/assessments`. Do not use a public tunnel for real candidate data.

## 2. Configure IntegrationHub

Create an integration in IntegrationHub, create an API key for it, then create a webhook for the event type `assessment.result`. The webhook creation response includes the signing secret; copy it into `ATS_WEBHOOK_SECRET` before starting the receiver.

The API is documented at `http://localhost:8000/docs`. The relevant routes are:

- `POST /api/v1/integrations` (JWT-authenticated)
- `POST /api/v1/integrations/{integration_id}/api-keys` (JWT-authenticated)
- `POST /api/v1/integrations/{integration_id}/webhooks` (JWT-authenticated)
- `POST /api/v1/events/trigger` (integration API key)

## 3. Publish an assessment result

Set the integration credentials:

```bash
export INTEGRATIONHUB_URL='http://localhost:8000'
export INTEGRATIONHUB_API_KEY='paste-the-integration-api-key-here'
```

Publish a sample completed assessment:

```bash
python examples/hackerrank-ats-demo/send_assessment.py \
  --candidate-id cand-1042 \
  --candidate-email candidate@example.com \
  --assessment-id assessment-778 \
  --status completed \
  --score 91
```

The command prints the IntegrationHub event and delivery identifiers. The webhook worker delivers the event asynchronously.

## 4. Verify the ATS record

```bash
curl http://localhost:8090/candidates
```

The response contains the candidate's latest assessment result. Re-delivery of the same event ID is acknowledged as a duplicate and does not apply the update twice.

## 5. Exercise idempotency

Run the publisher twice with the same idempotency key:

```bash
python examples/hackerrank-ats-demo/send_assessment.py \
  --candidate-id cand-1042 \
  --candidate-email candidate@example.com \
  --assessment-id assessment-778 \
  --status completed \
  --score 91 \
  --idempotency-key assessment-778-result-v1
```

IntegrationHub uses the idempotency key to prevent duplicate event creation. The receiver independently deduplicates delivery attempts by `X-IntegrationHub-Event-ID`.

## Security notes

- The receiver verifies the signature against the exact raw request bytes.
- The signing secret is read from an environment variable and must not be committed.
- The receiver rejects missing or invalid signatures.
- Event IDs are retained in memory for this demo. A production ATS integration should persist its idempotency ledger.
- The mock receiver is intentionally unauthenticated beyond webhook signature verification and must not be exposed with real candidate data.
- The mock receiver's in-memory candidate store resets when the process restarts.
