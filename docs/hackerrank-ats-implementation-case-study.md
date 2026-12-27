# Implementation case study: HackerRank for Work to ATS

## Scenario

A recruiting team uses HackerRank for Work to assess applicants, while its applicant tracking system (ATS) remains the system of record for candidate applications. Recruiters need assessment progress and results to appear against the correct application without repeatedly checking two systems.

This reference implementation demonstrates the integration boundary. It uses the HackerRank for Work v4 API, IntegrationHub's event intake and webhook delivery, and a local mock ATS. The candidate records in the preview are synthetic. No live customer deployment or production ATS connection is claimed.

## What the workflow does

1. **Read assessment activity.** The sync client lists accessible tests and paginates through each test's candidate attempts.
2. **Normalize the result.** HackerRank status, candidate identity, score and attempt timestamps are mapped into a stable `assessment.result` event.
3. **Protect against duplicate syncs.** A deterministic idempotency key is derived from the candidate attempt snapshot. Reprocessing an unchanged snapshot therefore reuses the same key.
4. **Deliver through the integration layer.** IntegrationHub accepts the event, persists it through its transactional outbox and dispatches a signed webhook.
5. **Update the receiving ATS.** The mock receiver verifies the HMAC signature, deduplicates the event ID and updates the candidate assessment record.
6. **Support the reverse workflow.** A separate invitation command can create a HackerRank test invitation from ATS application details. Preview is the default; invitation creation and candidate email are separate explicit opt-ins.

## System boundary

```text
HackerRank for Work
       |
       | OAuth client credentials / API key
       v
Assessment sync client
       |
       | normalized, idempotent event
       v
IntegrationHub event API
       |
       | PostgreSQL outbox -> Redis/RQ
       v
Signed webhook delivery
       |
       | HMAC verification + event-ID deduplication
       v
Mock ATS candidate record
```

The mock ATS is intentionally replaceable. A real implementation would substitute the receiver with the customer's ATS adapter and map the event to that platform's candidate/application identifiers and update semantics.

## Local persistence

The demo receiver stores candidate assessment snapshots and processed event IDs in a local SQLite database. This keeps the mock ATS state and duplicate-delivery checks intact when the receiver process restarts. Set `ATS_DB_PATH` to select the database file; otherwise it uses `~/.cache/integration-hub/hackerrank-ats-demo.sqlite3`. The database contains only the synthetic/local demo records unless an operator explicitly sends authorised candidate data to the receiver. In a customer rollout, the customer's ATS remains the system of record.

## Integration decisions

| Concern | Decision | Reason |
|---|---|---|
| Authentication | Prefer an organisation-managed OAuth client; retain API-key support for permitted development use | Keeps production access attributable to an integration and scopes it to required permissions |
| Permissions | Use `resources:read` for result sync; add `resources:write` only for invitations | Avoids granting write access to a read-only sync |
| Pagination | Follow the API's `limit` and `offset` contract, up to 100 records per page | Prevents silent truncation when a test has more than one page of candidates |
| Retries | Retry transient GET failures; do not automatically retry invitation POSTs | A timed-out write may already have created an invitation |
| Event identity | Derive an idempotency key from the attempt snapshot | Repeated polling of an unchanged result should not create new logical events |
| Delivery | Use IntegrationHub's signed webhook and transactional outbox | Separates API polling from receiver availability and provides durable delivery/retry handling |
| Receiver | Verify the exact request body and deduplicate event IDs | Rejects tampered requests and makes at-least-once delivery safe for the demo receiver |
| Candidate privacy | Use synthetic seed records in preview mode | Allows a product walkthrough without exposing real candidate information |

## Failure handling and operational notes

- **HackerRank rate limiting:** the client handles HTTP 429 and transient server responses for read-only requests with bounded retries. The documented recommendation is to stay at or below 10 requests per second.
- **Expired OAuth token:** the client reuses a cached token until shortly before expiry, then obtains a replacement.
- **Partial sync:** a failed page or request raises an error rather than silently treating an incomplete candidate list as complete.
- **Ambiguous invitation outcome:** invitation writes are not retried automatically. An operator should check HackerRank before attempting the invitation again.
- **Receiver unavailable:** IntegrationHub's durable outbox and delivery retry path decouple event acceptance from immediate receiver availability.
- **Duplicate delivery:** the mock ATS persists event IDs in SQLite and ignores a duplicate event, including after a receiver restart.
- **Invalid signature:** the receiver rejects requests that do not match the configured HMAC-SHA256 signature.
- **Live account access:** end-to-end verification against a real HackerRank organisation requires customer-authorised credentials and was not part of the automated test suite.

## Demo and verification

Run the synthetic dashboard locally:

```bash
ATS_DEMO_SEED=1 python examples/hackerrank-ats-demo/mock_ats.py
```

Then open `http://localhost:8090`. This preview requires no HackerRank credentials, IntegrationHub instance or webhook secret. It displays fictional candidate records and does not receive webhook events.

For the full local flow, configure an IntegrationHub instance, create an integration and API key, configure an `assessment.result` webhook, set the receiver signing secret, and supply an organisation-approved HackerRank credential. The sync command previews events by default; pass `--send` only after reviewing the output.

Relevant automated coverage includes authentication, token reuse, pagination, retry boundaries, invitation opt-in behavior, result mapping, stable idempotency, webhook signature rejection, successful receiver updates and duplicate delivery handling. CI also runs the repository's broader Python and Java worker quality checks.

## What would change for a customer rollout

Before production use, an implementation team would confirm the customer's ATS API contract, choose the stable ATS application identifier, agree which result fields may be stored, configure secret management and rotation, set monitoring and alert ownership, and test rate limits and failure recovery with a customer-approved sandbox. The local mock receiver is a contract demonstration, not a production ATS adapter.

## References

- [HackerRank for Work API v4](https://www.hackerrank.com/work/apidocs/v4)
- [HackerRank OAuth authentication](https://support.hackerrank.com/articles/1648801566-authenticate-hackerrank-api-requests-with-oauth)
- [IntegrationHub demo README](../examples/hackerrank-ats-demo/README.md)
- [IntegrationHub webhook contracts](webhook-cross-language-contracts.md)
