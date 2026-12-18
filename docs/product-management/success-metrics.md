# IntegrationHub — Product Success Metrics

## Purpose and measurement principles

This document defines product KPIs for webhook delivery reliability and operational experience.

The repository records per-attempt delivery state and duration, and the metrics endpoint exports selected aggregate measurements. Metrics are classified as:
- Existing: exported by the current metrics endpoint or Prometheus client.
- Derivable: calculable from current PostgreSQL delivery records, but not exported as a dedicated metric.
- Proposed: requires additional instrumentation, operational event capture or a new product decision.

No production KPI values, service-level objective or customer outcome is claimed. Numeric targets must be set only after an agreed workload and measured baseline exist.

## Measurement entities

### Delivery attempt

One row in webhook_deliveries. Each row has a delivery ID, event ID, webhook ID, attempt number, status, duration, response details and timing fields.

### Logical delivery chain

For product outcome metrics, use the pair (webhook_id, event_id) as the logical delivery chain. One accepted event can fan out to multiple webhooks, and each webhook receives its own chain. Automatic and manual retries create additional rows sharing the same event ID for that webhook.

The latest attempt state for a chain should be determined by latest created_at, with deterministic secondary ordering such as delivery ID. Do not count every attempt row as a separate logical event.

### Status semantics

Current statuses are PENDING, SUCCESS, FAILED and EXHAUSTED.

A FAILED row may be an intermediate attempt that has a subsequent pending automatic retry. A chain is resolved only when its latest row is SUCCESS, FAILED or EXHAUSTED and there is no later pending attempt. Attempt-row counts must not be presented as delivery-chain outcome counts.

### Cohort and reporting window

For rates, define the cohort using the first attempt's created_at within the reporting window, then evaluate the chain's latest known outcome at the reporting cutoff. State timezone, filters, included webhooks and cutoff time for each report.

## KPI definitions

### KPI-01 — Delivery success rate

Business meaning: proportion of resolved logical delivery chains whose latest attempt succeeded.

Formula: resolved chains with latest status SUCCESS ÷ all resolved chains with latest status SUCCESS, FAILED or EXHAUSTED × 100.

Numerator: distinct (webhook_id, event_id) chains whose latest attempt status is SUCCESS.

Denominator: distinct resolved chains whose latest attempt is SUCCESS, FAILED or EXHAUSTED. Exclude chains whose latest attempt remains PENDING.

Source: webhook_deliveries.status, webhook_id, event_id, created_at and delivery ID.

Classification: Derivable from PostgreSQL. Current exported status metric counts attempt rows and is not this chain-level rate.

Frequency: proposed hourly operational view and daily product summary after query/instrumentation validation.

Target: no approved numeric target. Establish a representative baseline, then approve an SLO with product/operations owner.

Limitations: success means the receiver returned 2xx; it does not prove downstream business transaction completion. Receiver-side deduplication remains required.

### KPI-02 — Failed-delivery rate

Business meaning: proportion of resolved logical delivery chains that ended unsuccessfully.

Formula: resolved chains with latest status FAILED or EXHAUSTED ÷ all resolved chains with latest status SUCCESS, FAILED or EXHAUSTED × 100.

Numerator: distinct chains whose latest attempt status is FAILED or EXHAUSTED.

Denominator: all resolved chains as defined above.

Source: webhook_deliveries status and chain identity fields.

Classification: Derivable from PostgreSQL; not currently exported as a chain-level rate.

Frequency: proposed hourly and daily.

Target: no numeric target approved. Set only after a baseline and after defining which receiver failures are within product control.

Limitations: a retryable FAILED attempt may later succeed. Count latest chain state, not every intermediate FAILED row. Segment by error category for diagnosis.

### KPI-03 — Retry rate

Business meaning: proportion of logical delivery chains requiring more than one persisted attempt row.

Formula: distinct chains with more than one delivery row ÷ all logical delivery chains in the cohort × 100.

Numerator: distinct (webhook_id, event_id) pairs with more than one row.

Denominator: distinct (webhook_id, event_id) pairs in the cohort.

Source: webhook_deliveries.webhook_id, event_id and created_at.

Classification: Derivable from PostgreSQL. Current metrics endpoint exposes integrationhub_webhook_retry_attempts_total as count of rows where attempt_number > 1; it is a count, not a rate.

Frequency: proposed daily, with separate near-real-time alert on sudden changes.

Target: no numeric target approved. Establish receiver- and workload-specific baseline; an increase may reflect receiver instability rather than sender defect.

Limitations: automatic retries increment attempt_number; manual retry creates a new row with default attempt_number. Chain-level row count captures both types, but current schema does not explicitly identify retry source. Do not infer manual retry counts from attempt_number alone.

### KPI-04 — Delivery latency

Business meaning: time spent by the sender performing an individual outbound delivery attempt.

Formula: duration_ms for the attempt, converted to the reporting unit. Aggregate average = SUM(duration_ms) ÷ COUNT(non-null duration_ms).

Numerator/denominator: not applicable to an individual observation; aggregate average uses sum and count as above.

Source: webhook_deliveries.duration_ms.

Classification: Existing as a database field and average aggregate in metrics endpoint. Full distribution is derivable from retained attempt rows.

Frequency: proposed per scrape for aggregate average and daily distribution.

Target: no approved numeric target. Set a percentile objective after establishing a controlled receiver baseline and separating network/receiver latency from internal queue delay.

Limitations: duration_ms measures worker attempt duration; it does not include time waiting in PostgreSQL outbox or RQ queue. Current average includes recorded attempts, not only successful attempts.

### KPI-05 — p50 and p95 delivery latency

Business meaning: median and tail duration of individual outbound attempts, to identify slow receiver/network behaviour hidden by an average.

Formula: 50th and 95th percentiles of duration_ms over the defined cohort. Report successful and failed attempts separately where useful.

Numerator/denominator: percentiles are calculated over selected non-null attempt observations; no ratio is used.

Source: webhook_deliveries.duration_ms, status, event_type, created_at and webhook_id.

Classification: Derivable from retained database observations; not currently exported as p50/p95 metrics. HTTP request histograms are not webhook delivery latency.

Frequency: proposed daily distribution and operational time series if a histogram is added.

Target: no numeric target approved. Establish baseline by event type and receiver cohort before setting percentile SLO.

Limitations: current metrics endpoint exposes only average recorded delivery duration. A histogram or percentile query and retention plan are required.

### KPI-06 — Pending-queue age

Business meaning: how long a due delivery attempt has remained pending beyond its scheduled eligibility time.

Formula for a due pending row: MAX(0, current_time - COALESCE(next_retry_at, created_at)).

For each reporting window, publish oldest due pending age and optionally p50/p95 due-pending age. Exclude retries whose next_retry_at remains in the future.

Source: webhook_deliveries.status, next_retry_at, created_at, queue_enqueued_at and processing_started_at.

Classification: Derivable from PostgreSQL; not currently exported as a dedicated metric. RQ queue depth exists but does not reveal the age of due pending database rows.

Frequency: proposed every scrape or dispatcher cycle, with alerts on age thresholds.

Target: no numeric target approved. Define maximum acceptable age based on event criticality, measured worker capacity and recovery objectives.

Limitations: pending age and RQ queue depth measure different stages. A row may be pending in PostgreSQL but not yet enqueued; a job may be queued or processing. Report stages separately where possible.

### KPI-07 — Recovery time after an operational interruption

Business meaning: elapsed time from the start of a recorded service/queue/worker interruption until normal processing is restored and backlog is draining within the agreed threshold.

Formula: service-restored timestamp minus outage-start timestamp.

Numerator/denominator: not applicable; this is an incident duration. Report median and maximum across comparable incidents when history exists.

Source: incident log or future operational-event record, together with readiness, worker health, queue depth and due-pending-age observations.

Classification: Proposed. Delivery table does not record dedicated outage-start and service-restored events.

Frequency: per incident; monthly/quarterly review after sufficient history.

Target: no recovery-time objective approved. Establish one after controlled interruption drills and dependency review.

Limitations: readiness returning healthy does not prove pending backlog has drained. Record service restoration and backlog recovery separately.

### KPI-08 — Retry exhaustion rate

Business meaning: proportion of resolved logical delivery chains that ended in EXHAUSTED.

Formula: resolved chains with latest status EXHAUSTED ÷ all resolved chains with latest status SUCCESS, FAILED or EXHAUSTED × 100.

Numerator: distinct chains whose latest row is EXHAUSTED.

Denominator: all resolved chains in the cohort.

Source: webhook_deliveries status, webhook_id, event_id and created_at.

Classification: Derivable from PostgreSQL. Current status metric counts attempt rows, not distinct chains.

Frequency: proposed hourly operational view and daily summary.

Target: no numeric target approved. Set after baseline; alert on material increase or exhausted deliveries for critical receivers.

Limitations: EXHAUSTED can mean retry limit reached or terminal condition such as destination-policy or secret-decryption failure. Segment by error category before interpreting the rate.

## Existing instrumentation inventory

| Current metric / field | Measurement | Implementation | Interpretation boundary |
|---|---|---|---|
| integrationhub_http_requests_total | HTTP request count by method, route and status | Metrics definitions (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/core/metrics.py) and request middleware | API traffic, not webhook delivery count |
| integrationhub_http_request_duration_seconds | HTTP request-duration histogram by method and route | Metrics definitions (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/core/metrics.py) and request middleware | API request latency, not outbound delivery latency |
| integrationhub_webhook_queue_depth | Current RQ queue count | Metrics definitions (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/core/metrics.py), dispatcher (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/workers/outbox_dispatcher.py), metrics route (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/metrics.py) | Queue depth only; not pending database row age |
| integrationhub_webhook_deliveries_by_status{status} | Database count of delivery rows grouped by status | Metrics route (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/metrics.py) | Attempt-row counts, not distinct delivery-chain outcomes |
| integrationhub_webhook_retry_attempts_total | Count of rows with attempt_number > 1 | Metrics route (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/metrics.py) | Aggregate retry-attempt count, not percentage; manual retries may start at attempt_number 1 |
| integrationhub_webhook_delivery_duration_average_milliseconds | Average non-null duration_ms | Metrics route (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/routes/v1/metrics.py) | Average attempt duration, not p50/p95 or event-to-success latency |
| created_at, next_retry_at, queue_enqueued_at, processing_started_at, delivered_at | Persisted lifecycle timestamps | Delivery model (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/app/models/webhook_delivery.py) | Supports diagnostic queries; no dedicated queue-age or recovery-time metric exported |

In production, the metrics endpoint requires X-Metrics-Token. Metrics and logs must not expose raw API keys, JWTs, signing secrets or sensitive payloads.

## Proposed instrumentation backlog

| ID | Change | Why required | Validation |
|---|---|---|---|
| MET-01 | Query/exporter for latest outcome per (webhook_id, event_id) | Correct chain-level success/failure/exhaustion rates | Compare exporter totals to independent SQL query |
| MET-02 | Histogram for outbound delivery duration | p50/p95 and tail-latency visibility | Compare histogram observations to duration_ms sample |
| MET-03 | Oldest due pending age and due-pending count | Detect stuck outbox rows | Inject an old due row and verify metric |
| MET-04 | Retry-source field (automatic/manual) | Separate retry pressure from operator replay | Create both retry types and verify separate counts |
| MET-05 | Incident start/restored/backlog-cleared events | Measure service and backlog recovery | Run controlled Redis and worker interruption drills |
| MET-06 | Alert rules and thresholds | Convert measurements into operator action | Test alert firing and recovery with controlled state |

## Reporting and interpretation rules

- State reporting window, timezone, environment and webhook cohort.
- Use logical delivery chains for success/failure/exhaustion rates; use attempt rows only for attempt-level metrics.
- Do not mix API request duration with outbound webhook duration.
- Do not equate queue depth with pending-queue age.
- Do not treat an intermediate FAILED attempt as final if a later retry exists.
- Separate automatic/manual retry where data supports it.
- Treat receiver 2xx as transport-level acceptance, not proof of downstream business completion.
- Show missing or unobserved values as unavailable, not zero.
- Do not claim a target is achieved until measurement is collected and compared to an approved target.

## Target approval

No numeric success-rate, latency, queue-age or recovery-time target is approved in the current repository. Recommended sequence:

1. Agree the metric's grain and time window.
2. Implement and validate the calculation against delivery records.
3. Collect a representative baseline under controlled and normal conditions.
4. Segment by receiver, event type and environment where appropriate.
5. Agree an achievable objective with its owner.
6. Add alerting and record exceptions rather than silently changing thresholds.
