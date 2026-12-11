# Partner adapter integration contract

## Scope

The partner package owns the two source API simulators, partner-specific mapping,
a common adapter protocol/registry, configured HTTP transport and focused tests.
It does not own ingestion orchestration, retry scheduling, catalog persistence,
SQLAlchemy models, migrations, central route registration or webhook delivery.

## Canonical DTO contract (Account 1)

Adapters return Account 1's DTOs from \`app.schemas.catalog\`. This package does
not define a parallel catalog model.

- \`CanonicalCatalogSnapshot(schema_version, catalog_updated_at, records)\`
- \`CanonicalCatalogRecord(record_index, raw_payload, product, adapter_errors)\`
- \`CanonicalProduct(external_product_id, product_name, description, price_amount, currency_code, availability_status, external_category_id, category_name, source_updated_at, variants, modifier_groups, present_fields)\`
- \`CanonicalVariant(external_variant_id, name, sku, price_override, availability)\`
- \`CanonicalModifierGroup(external_group_id, name, minimum_selections, maximum_selections, is_required, options)\`
- \`CanonicalModifierOption(external_option_id, name, price_adjustment, availability)\`
- \`CanonicalAdapterError(code, message, field)\`

The lazy bridge in \`app.partners.canonical\` imports
\`CanonicalCatalogSnapshot\` and calls \`model_validate\`. Adapter tests inject an
identity snapshot factory for source parsing. The default adapter path is
validated against Account 1's actual Pydantic DTO when
\`app.schemas.catalog\` is present.

### Field mappings

Alpha's flat source keys map to the canonical mutable fields as follows:

| Alpha source field | Canonical field |
| --- | --- |
| \`product_id\` | \`external_product_id\` |
| \`product_name\` | \`product_name\` |
| \`description\` | \`description\` |
| \`product_price\` | \`price_amount\` |
| \`currency\` | \`currency_code\` |
| \`stock_status\` | \`availability_status\` |
| \`category_code\` | \`external_category_id\` |
| \`category_name\` | \`category_name\` |
| \`updated_at\` | \`source_updated_at\` |
| \`variants\` | \`variants\` |
| \`modifier_groups\` | \`modifier_groups\` |

Beta maps its nested \`item\`, \`amount\`, \`availability\`, \`taxonomy\`,
\`updated\`, \`variants\` and \`modifier_sets\` blocks to the same canonical
fields. Beta's \`location.currency\` is used as a fallback when
\`amount.currency\` is omitted.

Product and child identifiers map to the canonical external identifier fields.
Partner merchant/store identifiers are validated at the envelope boundary but
are not duplicated in the canonical snapshot: Account 1's
\`CatalogConnection\` supplies the internal merchant/store scope to Account 3.
The partner type is also supplied by that connection. Account 3 should retain
the complete original response in \`CatalogIngestionRun.raw_catalog_snapshot\`;
each canonical record independently retains its untouched source product in
\`raw_payload\`.

### Presence and record validation

\`CanonicalProduct.present_fields\` is derived only from actual source-key
presence and contains canonical field names. A missing source field is omitted
from the product dictionary; explicit null is passed as null; an explicitly
present empty list is passed as an empty list. This preserves Account 1's
patch semantics. An absent description or timestamp is not treated as an
explicit clear.

A malformed individual product is retained as a
\`CanonicalCatalogRecord\` with its source \`raw_payload\`, \`product=None\` and
one or more \`CanonicalAdapterError\` entries. Whole-response shape errors and
invalid catalog timestamps raise \`PartnerPayloadError\`. Unsupported schema
versions raise \`UnsupportedPartnerSchemaError\`. Invalid product identity,
name, base price, currency, availability, nested variant/modifier structure or
selection limits quarantine only that record. Unknown category identifiers
are preserved in \`external_category_id\` for Account 3/Account 1's unmapped
category handling; no demo-only taxonomy whitelist is applied.

Base prices and variant price overrides must be finite, non-negative
\`Decimal\` values. Modifier adjustments may be negative (for discounts).
Timestamps are timezone-aware UTC; naive ISO timestamps are interpreted as UTC.
Availability maps Alpha and Beta aliases to the shared database values
\`in_stock\`, \`out_of_stock\`, \`preorder\` and \`discontinued\`.
Canonical variant/option availability is represented as \`bool | None\`.

## Exported adapter interface

\`\`\`python
from app.partners.protocol import PartnerAdapter
from app.partners.registry import get_partner_adapter

alpha_adapter: PartnerAdapter = get_partner_adapter("alpha")
snapshot = alpha_adapter.normalize(alpha_payload)

beta_adapter = get_partner_adapter("beta")
beta_snapshot = beta_adapter.normalize(beta_payload)
\`\`\`

Supported registry keys are \`alpha\` and \`beta\`. Both adapters implement
\`normalize(payload: object) -> CanonicalCatalogSnapshot\`. Unsupported
partner types raise \`PartnerError\` with
\`PartnerFailureClassification.PERMANENT_SCHEMA_ERROR\`.

## HTTP transport contract (Account 3)

\`\`\`python
from app.partners.client import PartnerHttpClient
from app.partners.registry import get_partner_adapter
from app.partners.settings import get_partner_settings

settings = get_partner_settings()
with PartnerHttpClient(
    settings.PARTNER_ALPHA_CATALOG_URL,
    connect_timeout=settings.PARTNER_CONNECT_TIMEOUT_SECONDS,
    read_timeout=settings.PARTNER_READ_TIMEOUT_SECONDS,
    write_timeout=settings.PARTNER_WRITE_TIMEOUT_SECONDS,
    pool_timeout=settings.PARTNER_POOL_TIMEOUT_SECONDS,
    max_response_bytes=settings.PARTNER_RESPONSE_MAX_BYTES,
) as client:
    result = client.get_json()

snapshot = get_partner_adapter("alpha").normalize(result.payload)
\`\`\`

\`PartnerHttpClient\` is synchronous and context-managed. Its endpoint is
constructed from trusted server-side configuration; \`get_json()\` accepts no
URL or path argument. Remote partner endpoints must use HTTPS; HTTP is allowed
only for loopback simulators. Redirects are not followed. The client uses
explicit connect/read/write/pool timeouts, reads the decoded body in bounded
chunks before JSON parsing, checks the response content type and performs
exactly one request. It never logs credentials, request headers or response
bodies.

Success returns \`PartnerHttpResult\` with \`status_code\`, \`payload\`,
\`content_type\` and \`retry_after_seconds\`. Retry-After supports delta-seconds
and HTTP-date values. The client never sleeps or retries; Account 3 owns that
policy.

### Exception contract

| Exception | Classification | Retry guidance |
| --- | --- | --- |
| \`PartnerTransportError\` timeout/connection | \`TRANSIENT\` | Caller may retry |
| \`PartnerTransportError\` HTTP 429 | \`RATE_LIMITED\` | Caller may defer using Retry-After |
| \`PartnerTransportError\` HTTP 5xx | \`TRANSIENT\` | Caller may retry |
| \`PartnerTransportError\` HTTP 401 | \`AUTHENTICATION_FAILURE\` | Fix credentials first |
| \`PartnerTransportError\` HTTP 403 | \`AUTHORIZATION_FAILURE\` | Fix permissions first |
| \`PartnerTransportError\` other non-2xx/redirect | \`HTTP_ERROR\` | Do not blindly retry |
| \`PartnerMalformedResponseError\` | \`MALFORMED_RESPONSE\` | Do not blindly retry |
| \`PartnerPayloadError\` | \`MALFORMED_RESPONSE\` | Quarantine or reject input |
| \`UnsupportedPartnerSchemaError\` | \`PERMANENT_SCHEMA_ERROR\` | Requires adapter update |

Every \`PartnerError\` exposes \`message\`, \`classification\`, optional
\`status_code\` and optional \`retry_after_seconds\`. The client does not expose
sensitive response material in exception strings.

## Simulated APIs

Account 3 imports the standalone router; the application route aggregator is
not modified here.

\`\`\`python
from app.partners.simulator_api import router as partner_simulator_router

api_router.include_router(partner_simulator_router)
\`\`\`

Routes:

- \`GET /demo/partners/alpha/catalog\`
- \`GET /demo/partners/beta/catalog\`

The fixtures are deterministic. The simulator accepts only its configured
demo merchant/store identifiers; it does not allow arbitrary merchant/store
creation. Enumerated scenarios are \`normal\`, \`timeout\` (504),
\`rate_limited\` (429 + Retry-After), \`unavailable\` (503),
\`malformed_json\` and \`malformed_payload\`. There is no arbitrary
status/body/URL injection route.

Local development enables the simulator by default. Staging requires explicit
\`PARTNER_SIMULATORS_ENABLED=true\` or \`PARTNER_DEMO_MODE=true\`. Production
settings reject either flag and return an empty simulator router.

## Partner settings

- \`PARTNER_ALPHA_CATALOG_URL\` and \`PARTNER_BETA_CATALOG_URL\`: configured endpoints (loopback HTTP or remote HTTPS).
- \`PARTNER_CONNECT_TIMEOUT_SECONDS\`: default 3.
- \`PARTNER_READ_TIMEOUT_SECONDS\`: default 10.
- \`PARTNER_WRITE_TIMEOUT_SECONDS\`: default 5.
- \`PARTNER_POOL_TIMEOUT_SECONDS\`: default 3.
- \`PARTNER_RESPONSE_MAX_BYTES\`: default 1 MiB.
- \`PARTNER_SIMULATORS_ENABLED\`: explicit simulator toggle.
- \`PARTNER_DEMO_MODE\`: explicit staging demo mode; forbidden in production.

## Offline tests

Run \`pytest -q tests/partners\`. Tests use committed JSON fixtures,
\`httpx.MockTransport\` and FastAPI \`TestClient\`. No external merchant service,
PostgreSQL or Redis is required for this test group.
