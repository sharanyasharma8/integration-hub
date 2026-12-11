# Catalog acceptance integration tests

The canonical catalog domain and DTOs are now on \`main\`:
- SQLAlchemy models for merchants, stores, catalog connections, categories,
  products, variants, modifier groups/options and ingestion run/record history.
- Alembic migration \`0006_catalog_domain\`.
- Shared DTOs in \`app.schemas.catalog\`, including authoritative
  \`present_fields\` semantics and structured record-level adapter errors.

The Alpha/Beta adapter implementations are in open draft PR #10; they are not
yet merged. The ingestion workflow/API, persistence orchestration, retry and
replay paths are not yet present on main. Do not introduce speculative module
imports or fake service classes to make tests import.

When the Account 3 workflow is integrated, add complete tests here using:
- The real FastAPI application and its authenticated integration boundary.
- The repository's PostgreSQL service, SQLAlchemy persistence and Alembic
  migrations.
- Account 2's deterministic Alpha/Beta simulators or controlled HTTPX
  transports; never public partner internet services.
- Real persisted rows for categories, products, variants, modifiers, ingestion
  runs and per-record outcomes.

Requirements to cover are recorded in
[\`docs/CATALOG_INGESTION_TEST_MATRIX.md\`]. Each scenario must verify database
state and run/record history, not just a successful HTTP response or mocked
repository call.
