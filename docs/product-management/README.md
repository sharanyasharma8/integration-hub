# Product documentation

This folder describes the product requirements, user stories, priorities, risks, and success measures for IntegrationHub.

These documents focus on integration management and webhook delivery. Catalog ingestion is covered separately in the catalog design, contract, operations, recovery, and test guides.

## Documents

| Document | Purpose |
|---|---|
| Product requirements (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/product-management/prd.md) | Product problem hypothesis, target users, objectives, requirements, workflow, constraints and acceptance criteria |
| User stories (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/product-management/user-stories.md) | User stories and testable acceptance criteria tied to actual API routes and services |
| Product backlog (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/product-management/product-backlog.md) | MoSCoW-prioritised backlog, evidence gaps, dependencies and phased roadmap |
| UAT traceability (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/product-management/uat-traceability.md) | Requirement-to-story-to-test traceability and UAT status |
| Risk register (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/product-management/risk-register.md) | Product, security, operational and dependency risks with existing and proposed mitigations |
| Success metrics (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/product-management/success-metrics.md) | KPI definitions, formulas, sources, current instrumentation and proposed targets |

## How to use this folder

1. Start with the PRD to understand the product problem hypothesis, users, core workflow and scope.
2. Use the user stories to translate each capability into observable acceptance behaviour.
3. Use the backlog to understand what is implemented, what still needs evidence and what is proposed.
4. Use the traceability matrix to follow requirements through automated tests and future UAT.
5. Use the risk register to understand failure modes, residual risk and operational dependencies.
6. Use the success-metrics document to interpret current telemetry and identify measurement gaps.

## Relationship to technical documentation

The product documents refer to the implementation and operational sources of truth:

- Repository README (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/README.md)
- Operations guide (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/operations.md)
- Security and threat model (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/security.md)
- Render deployment runbook (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/docs/render-deployment.md)
- Application routes (Link: https://github.com/sharanyasharma8/integration-hub/tree/main/app/routes/v1)
- Services (Link: https://github.com/sharanyasharma8/integration-hub/tree/main/app/services)
- Workers (Link: https://github.com/sharanyasharma8/integration-hub/tree/main/app/workers)
- Models (Link: https://github.com/sharanyasharma8/integration-hub/tree/main/app/models)
- Automated tests (Link: https://github.com/sharanyasharma8/integration-hub/tree/main/tests)
- CI workflow (Link: https://github.com/sharanyasharma8/integration-hub/blob/main/.github/workflows/ci.yml)

Technical documentation remains authoritative for endpoint mechanics, environment setup, security controls and operational procedures. This folder explains user problems, product requirements, acceptance logic, priorities and product-level measurements.

## Evidence and status rules

- “Implemented in main” means relevant code is present on the reviewed main branch; it does not automatically mean customer UAT or production acceptance.
- Automated CI and integration tests are not UAT.
- Open PR changes are not treated as main-branch implementation.
- Metrics marked derivable or proposed are not described as current exported telemetry.
- Numeric performance targets are not invented where no approved SLO or measured production baseline exists.
- Delivery is at least once, not exactly once. Receiver-side deduplication remains part of the integration contract.

## Current evidence

The main branch contains the application, integration, webhook, catalog, and recovery implementations described in these documents. The CI workflow runs Python tests against PostgreSQL and Redis, validates migrations and backfills, runs Ruff, builds the application image, and verifies the Java worker. Automated tests are not customer UAT or production acceptance.


