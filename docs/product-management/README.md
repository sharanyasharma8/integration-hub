# IntegrationHub Product Management Case Study

This folder documents the product-management view of IntegrationHub. It complements the application and operational documentation rather than replacing it.

## Documents

| Document | Purpose |
|---|---|
| [PRD.md](PRD.md) | Product problem hypothesis, target users, objectives, requirements, workflow, constraints and acceptance criteria |
| [USER_STORIES.md](USER_STORIES.md) | User stories and testable acceptance criteria tied to actual API routes and services |
| [PRODUCT_BACKLOG.md](PRODUCT_BACKLOG.md) | MoSCoW-prioritised backlog, evidence gaps, dependencies and phased roadmap |
| [UAT_TRACEABILITY.md](UAT_TRACEABILITY.md) | Requirement-to-story-to-test traceability and UAT status |
| [RISK_REGISTER.md](RISK_REGISTER.md) | Product, security, operational and dependency risks with existing and proposed mitigations |
| [SUCCESS_METRICS.md](SUCCESS_METRICS.md) | KPI definitions, formulas, sources, current instrumentation and proposed targets |

## How to use this folder

1. Start with the PRD to understand the product problem hypothesis, users, core workflow and scope.
2. Use the user stories to translate each capability into observable acceptance behaviour.
3. Use the backlog to understand what is implemented, what still needs evidence and what is proposed.
4. Use the traceability matrix to follow requirements through automated tests and future UAT.
5. Use the risk register to understand failure modes, residual risk and operational dependencies.
6. Use the success-metrics document to interpret current telemetry and identify measurement gaps.

## Relationship to technical documentation

The product documents refer to the implementation and operational sources of truth:

- [Repository README](../../README.md)
- [Operations guide](../OPERATIONS.md)
- [Security and threat model](../SECURITY.md)
- [Render deployment runbook](../RENDER_DEPLOYMENT.md)
- [Application routes](../../app/routes/v1/)
- [Services](../../app/services/)
- [Workers](../../app/workers/)
- [Models](../../app/models/)
- [Automated tests](../../tests/)
- [CI workflow](../../.github/workflows/ci.yml)

Technical documentation remains authoritative for endpoint mechanics, environment setup, security controls and operational procedures. This folder explains user problems, product requirements, acceptance logic, priorities and product-level measurements.

## Evidence and status rules

- “Implemented in main” means relevant code is present on the reviewed main branch; it does not automatically mean customer UAT or production acceptance.
- Automated CI and integration tests are not UAT.
- Open PR changes are not treated as main-branch implementation.
- Metrics marked derivable or proposed are not described as current exported telemetry.
- Numeric performance targets are not invented where no approved SLO or measured production baseline exists.
- Delivery is at least once, not exactly once. Receiver-side deduplication remains part of the integration contract.

## Baseline reviewed

- Main commit: b1f7d28a7f64df2466926eceb518208e66f7b2ef.
- Main CI run: [#47823907880](https://github.com/sharanyasharma8/integration-hub/actions/runs/47823907880), successful on main commit b1f7d28a7f64df2466926eceb518208e66f7b2ef; 77 Python tests passed; 73% Python line coverage; 20 Java tests passed. The workflow also verified the 501-row payload backfill and built both runtime images.
- [PR #6](https://github.com/sharanyasharma8/integration-hub/pull/6) integrated API-key service security tests, PostgreSQL-backed worker outcome tests, and Python AES-GCM dual-read/rotation support. The former [PR #1](https://github.com/sharanyasharma8/integration-hub/pull/1) was superseded and closed after its useful coverage was integrated or replaced.

This documentation is an evidence-backed product case study of the repository. It does not represent external customer research, a deployed production service, formal UAT, a certified security assessment or professional project-management tool history.
