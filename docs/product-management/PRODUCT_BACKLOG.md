# IntegrationHub — Prioritised Product Backlog and Roadmap

## 1. Purpose

This backlog organises current IntegrationHub capabilities and proposed improvements by business value, urgency, dependency and technical risk.

It is a portfolio planning artefact, not a record of a professional Jira/Rally installation or historical sprint plan. No historical delivery dates, team capacity or delivery estimates are inferred.

## 2. Prioritisation method

MoSCoW is the primary priority label:
- **Must:** necessary to preserve the core integration/delivery contract or close a material security/reliability gap.
- **Should:** high-value reliability, observability or test improvements.
- **Could:** useful enhancements that can follow after the core path is validated.
- **Won't for this scope:** explicitly excluded from the current product scope.

Business value, urgency and technical risk use qualitative High/Medium/Low assessments, not measured customer research. Dependencies and effort are relative S/M/L, not engineering estimates.

## 3. Current main-branch baseline — implemented capabilities

“Implemented” means the feature is present in main. It does not mean every journey passed UAT or production acceptance.

| ID | Capability | Value | Urgency | Technical risk | Dependency | Relative effort | Evidence / status |
|---|---|---|---|---|---|---|---|
| PB-01 | User authentication and owned integration lifecycle | High | High | Medium | PostgreSQL, JWT | M | Implemented; routes/services and CI exist |
| PB-02 | Integration-scoped API-key creation, listing, rotation and deletion | High | High | High | PB-01 | M | Implemented; API-key create/authentication/revocation service tests in tests/test_api_key_security.py; route UAT remains pending |
| PB-03 | Webhook registration, URL validation and deactivation | High | High | High | PB-01 | M | Implemented; schema, service and URL tests exist |
| PB-04 | Required event idempotency and per-webhook delivery intent | High | High | High | PB-03, PostgreSQL | M | Implemented; PostgreSQL concurrency/conflict tests exist |
| PB-05 | Transactional PostgreSQL outbox and Redis/RQ dispatcher | High | High | High | PB-04, Redis, worker | L | Implemented; enqueue rollback/due-row tests exist |
| PB-06 | HMAC-signed outbound requests and pinned public destination connections | High | High | High | PB-03, encrypted secret | L | Implemented; signer, URL-safety and pinned-HTTP tests exist |
| PB-07 | Automatic retries with bounded backoff and attempt records | High | High | High | PB-05, PB-06 | M | Implemented; retry-policy tests plus PostgreSQL-backed worker tests for retryable 503 and permanent 400 outcomes |
| PB-08 | Delivery history and manual retry endpoint | High | Medium | Medium | PB-07 | M | Implemented; direct endpoint tests/UAT not identified |
| PB-09 | Health/readiness, request metrics and selected delivery measurements | Medium | High | Medium | PostgreSQL, Redis, Prometheus client | M | Implemented; queue depth/status counts/average duration exist, broader KPIs do not |
| PB-10 | CI with PostgreSQL 16 and Redis 7, migrations, lint, build and tests | High | High | Medium | GitHub Actions | M | Implemented; main run #47823907880 passed 77 Python tests and 20 Java tests |

### Evidence note

Current main workflow run [#47823907880](https://github.com/sharanyasharma8/integration-hub/actions/runs/47823907880) completed successfully on the reviewed main commit. The Python job reported 77 passed tests and 73% line coverage; the Java job reported 20 passing tests. The migration job verified 501 historical payload rows across the 500-row batch boundary plus one legacy insert. This is automated CI evidence, not UAT, production load testing, live receiver acceptance or a security certification.

## 4. Open or incomplete evidence items

| ID | Item | Value / urgency / risk | Dependency | Priority | Current state |
|---|---|---|---|---|---|
| PB-11 | Review and integrate additional API-key and worker tests | High / High / Medium | Integrated through PR #6 | Must before counting tests as main evidence | API-key service tests and database-backed delivery outcome tests are now in main through [PR #6](https://github.com/sharanyasharma8/integration-hub/pull/6); [PR #1](https://github.com/sharanyasharma8/integration-hub/pull/1) was superseded and closed |
| PB-12 | Add main-branch tests for integration ownership and API-key lifecycle | High / High / High | Additional tests now in main; remaining direct rotation-route acceptance | Must | Main has hashing primitives, but dedicated ownership/rotation/revocation coverage is limited |
| PB-13 | Add direct tests for webhook registration/deactivation and delivery-history/manual-retry endpoints | High / Medium / Medium | API test fixtures | Should | Routes/services exist; direct endpoint coverage not identified |
| PB-14 | Add full delivery-worker tests to main | High / High / High | Controlled HTTP mocks and fake/real persistence | Must | Main has PostgreSQL-backed delivery-worker tests for 2xx, retryable 503 and permanent 400 outcomes; live receiver acceptance remains pending |
| PB-15 | Add a controlled end-to-end receiver acceptance scenario | High / Medium / High | Test environment, HTTPS receiver and credentials | Should | No actual live receiver acceptance evidence identified |
| PB-16 | Conduct Redis/worker interruption and recovery drill | High / High / High | PostgreSQL, Redis and separate worker runtime | Must | Component-level enqueue-failure test exists; live drill not executed |
| PB-17 | Perform real webhook encryption-key rotation drill | High / Medium / High | Test environment and active/previous Fernet keys | Should | Unit-level rotation tests exist; deployment-level evidence not identified |
| PB-18 | Record UAT for core user journeys | Medium / Medium / Low | Test scenarios and controlled environment | Should | UAT not executed; no UAT record identified |

## 5. Proposed product improvements

| ID | Improvement | Consumer/operational value | Urgency | Technical risk | Dependencies | Relative effort | Priority |
|---|---|---|---|---|---|---|---|
| PB-19 | Expose delivery-chain success and failure rates, not only attempt-row counts | High | High | Medium | Delivery-chain aggregation semantics | M | Should |
| PB-20 | Export p50/p95 delivery latency histograms | High | Medium | Low | Stable latency definition | M | Should |
| PB-21 | Add due-pending queue-age and oldest-pending measurements | High | High | Medium | PostgreSQL query and metrics design | M | Must |
| PB-22 | Record incident/outage start and recovery timestamps | Medium | Medium | Medium | Incident/runbook process or event record | M | Could |
| PB-23 | Add alert thresholds and operator dashboard for backlog/exhausted attempts/dependency health | High | High | Medium | PB-19 through PB-22 and monitoring destination | M/L | Should |
| PB-24 | Add retry-source metadata to distinguish automatic and manual replay | Medium | Medium | Medium | Delivery schema/migration | M | Should |
| PB-25 | Introduce optional fine-grained API-key scopes | Medium | Low | High | Permission model and compatibility review | L | Could |
| PB-26 | Define key expiry, expiry notifications and rotation policy | Medium | Medium | Medium | Credential lifecycle requirements | M | Could |
| PB-27 | Add receiver-facing verification and deduplication example | Medium | Medium | Low | Documentation and sample receiver | S | Could |
| PB-28 | Add controlled load and failure testing with explicit limits | High | Medium | High | Repeatable staging environment and workload profile | L | Should |

## 6. Prioritisation rationale

### Must

The product promise depends on secure credentials, durable event acceptance, recoverable asynchronous delivery and accurate retry handling. Direct tests for key lifecycle and delivery-worker paths should be closed before claiming those paths fully verified. A real interruption drill is also important because outbox durability is a core product differentiator.

### Should

Queue age, event-chain outcomes and latency percentiles are needed to operate the service responsibly. Current metrics provide queue depth, status-row counts, retry-attempt count and average recorded duration, but not every KPI needed for operational decisions. Controlled receiver testing and actual UAT would strengthen acceptance.

### Could

Finer API scopes, key expiry and receiver sample code could improve usability/security posture, but require further product decisions and should not displace validation of the current contract.

### Won't for this scope

- Full organisation/tenant hierarchy.
- Graphical workflow builder.
- Exactly-once delivery claims.
- Unbounded retries.
- Production SLO or availability guarantee without measured evidence.
- Full customer support or incident-management product.

## 7. Delivery roadmap

The roadmap is dependency-based and contains no invented calendar commitments.

| Phase | Outcome | Backlog items | Exit criteria |
|---|---|---|---|
| Phase 0 — Existing baseline | Document implemented integration, credential, webhook, outbox and delivery behaviour | PB-01 to PB-10 | Code and CI evidence mapped; limitations explicit |
| Phase 1 — Test evidence closure | Bring API-key and delivery-worker tests into accepted main baseline and cover endpoint gaps | PB-11 to PB-14 | Reviewed PR merged; tests run on main; gaps recorded |
| Phase 2 — Operational acceptance | Demonstrate delivery/recovery in controlled environment; run key-rotation and receiver scenarios | PB-15 to PB-18 | Actual execution records, timestamps and outcomes; defects tracked |
| Phase 3 — Product observability | Measure chain outcomes, tail latency and pending queue age | PB-19 to PB-24 | Definitions reviewed; instrumentation validated against database |
| Phase 4 — Operational maturity | Add alerting/dashboard and controlled workload testing | PB-23, PB-28 | Alert tests and workload results recorded; limits/runbooks updated |
| Phase 5 — Optional expansion | Improve receiver onboarding and credential permissions/lifecycle | PB-25 to PB-27 | Product decision and compatibility plan approved |

## 8. Dependencies and sequencing

1. The former PR #1 test proposal has been superseded; main includes service-level API-key security tests and PostgreSQL-backed delivery-worker outcome tests. Keep live receiver, cutover, rollback and UAT evidence separate.
2. API-key and delivery-worker test gaps should be closed before final product acceptance.
3. Live receiver and infrastructure recovery tests require PostgreSQL, Redis, a separate worker and a controlled HTTPS receiver.
4. Delivery-chain metrics require a precise definition keyed by webhook_id and event_id. Counting attempt rows as logical events would overstate delivery volume and distort outcome rates.
5. Manual retry currently creates another row for the same event_id with default attempt_number. A reliable automatic-versus-manual retry KPI needs explicit retry-source metadata or a query definition that does not rely on attempt_number alone.
6. p50/p95 metrics require retained individual duration observations or a suitable histogram; the current aggregate average is insufficient.
7. Recovery-time measurement requires an outage-start event and service-restored event; neither is stored as a dedicated measurement in the current delivery model.

## 9. Backlog governance

For every future backlog change, record why the item matters to a defined user/outcome, whether it changes an API or delivery contract, dependencies and migration impact, security/reliability risk, measurable acceptance criteria and the type of evidence required.

Do not mark an item complete merely because a branch exists or a PR has been opened. Require accepted code, applicable checks and the evidence type stated in its exit criteria.
