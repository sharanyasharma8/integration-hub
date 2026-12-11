# Partner adapter integration contract

## Scope

The partner package owns the simulated Alpha/Beta APIs, partner-specific mapping,
the shared adapter protocol/registry, configured HTTP transport and focused
tests. It does not own catalog persistence, ingestion orchestration, retry
scheduling, SQLAlchemy models, migrations, route aggregation or webhook delivery.

## Canonical DTO contract (Account 1)

Adapters return Account 1's DTOs from `app.schemas.catalog`; no second catalog
model is defined in this package.

- `CanonicalCatalogSnapshot(schema_version, external_merchant_id, external_store_id, catalog_updated_at, records)`
- `CanonicalCatalogRecord(record_index, raw_payload, product, adapter_errors)`
- `CanonicalProduct(external_product_id, product_name, description, price_amount, currency_code, availability_status, external_category_id, category_name, source_updated_at, variants, modifier_groups, present_fields)`
- `CanonicalVariant(external_variant_id, name, sku, price_override, availability)`
- `CanonicalModifierGroup(external_group_id, name, minimum_selections, maximum_selections, is_required, options)`
- `CanonicalModifierOption(external_option_id, name, price_adjustment, availability)`
- `CanonicalAdapterError(code, message, field)`

**Merged Account 1 contract:** PR #11 is merged into `main`. The required,
non-empty `external_merchant_id` and `external_store_id` fields are part of
the canonical snapshot DTO, and the partner branch is based on that updated
mainline contract. The canonical bridge still fails closed if an older DTO is
used; it never drops partner identity or moves it into an adapter-only side
channel.

The adapters already construct these fields in the snapshot data:

- Alpha: `merchant_id` → `external_merchant_id`; `store_id` → `external_store_id`.
- Beta: `merchant.id` → `external_merchant_id`; `location.id` → `external_store_id`.

Account 3 must compare both values against the configured `CatalogConnection`
before writing any product. A mismatch must reject the snapshot before any
product persistence. The complete original envelope should also be retained in
`CatalogIngestionRun.raw_catalog_snapshot`; each canonical record preserves its
untouched source product in `raw_payload`.

### Field mappings

Alpha's flat source keys map as follows:

| Alpha source field | Canonical field |
| --- | --- |
| `product_id` | `external_product_id` |
| `product_name` | `product_name` |
| `description` | `description` |
| `product_price` | `price_amount` |
| `currency` | `currency_code` |
| `stock_status` | `availability_status` |
| `category_code` | `external_category_id` |
| `category_name` | `category_name` |
| `updated_at` | `source_updated_at` |
| `variants` | `variants` |
| `modifier_groups` | `modifier_groups` |

Beta maps nested `item`, `amount`, `availability`, `taxonomy`, `updated`,
`variants` and `modifier_sets` blocks to the same canonical fields. The
`location.currency` envelope value is used as Beta's currency fallback and is
treated as supplied source information.

### Partial updates and presence semantics

`CanonicalProduct.present_fields` is derived strictly from partner source-key
presence. It is not inferred from non-null parsed values.

- Source key absent: the canonical value key is omitted and the name is absent
  from `present_fields`; no validation error is generated.
- Source key supplied with invalid content: the product record is quarantined
  with a structured `CanonicalAdapterError`.
- Source key supplied with a valid nullable `None` or empty collection: that
  value is included and declared in `present_fields`.
- Non-nullable canonical fields (`product_name`, `price_amount`, `currency_code`,
  `availability_status`) cannot be explicitly cleared under the current DTO.
  Explicit `None` for them is therefore a record-level validation error.

A partial product with an identifier and just `product_name`, or just
`availability_status`, normalizes successfully without inventing price,
currency, description or any other omitted field. Account 3 enforces mandatory
creation fields when there is no existing product to patch.

### Duplicate batch outcomes (Account 3)

Duplicate decisions are made over the full input batch before any record is
accepted:

| Situation | Canonical record outcome |
| --- | --- |
| First occurrence of identical source content | Normal product / normal record validation |
| Additional identical JSON content with same external ID | `product=None`, adapter error code `duplicate_identical_product` (no-op) |
| Two or more distinct source records with the same external ID | Every record for that ID has `product=None` and `conflicting_duplicate_product` |

Conflict detection is independent of which row appeared first. No conflicting
record is accepted; Account 3 can quarantine all conflict rows. The stable
error codes are part of the adapter/ingestion handoff.

### Variants and modifiers

Missing variant availability and missing modifier-option availability are
omitted from child DTO payloads, so their canonical `availability` property is
`None` and `availability` is absent from that child model's
`model_fields_set`. Explicit booleans `true` and `false` remain `True` and
`False`; known partner strings map to booleans and an explicit `"unknown"`
maps to `None`. When availability is supplied, its field name is present in
`model_fields_set`. Negative modifier price adjustments are preserved as
`Decimal` discounts.

Nested modifier options preserve source-key presence from partner mapping through
the shared normalizer into the actual `CanonicalModifierGroup` Pydantic model:

| Partner Alpha source | Partner Beta source | Canonical DTO result | `model_fields_set` |
| --- | --- | --- | --- |
| `options` key omitted | `choices` key omitted | Pydantic default gives `group.options == []`; this default is not a clear | Does not contain `options` |
| `options: []` | `choices: []` | Empty list, an explicit clear | Contains `options` |
| Non-empty `options` | Non-empty `choices` | Normalized option list | Contains `options` |
| `options: null` | `choices: null` | Record-level `malformed_modifier_options` error; product is quarantined | No successful product DTO |
| Non-array value | Non-array value | Record-level `malformed_modifier_options` error; product is quarantined | No successful product DTO |

The adapter never substitutes an empty array for an omitted collection. Consumers
must inspect `CanonicalModifierGroup.model_fields_set` when deciding whether to
preserve existing nested options or clear them. This is the distinction Account
3's Pydantic patch handling relies on. Top-level omitted collections are likewise
not marked present; explicit empty top-level arrays remain present as empty lists.
Malformed nested option records continue to produce record-level adapter errors.

Base prices and variant price overrides must be finite non-negative `Decimal`
values. Modifier adjustments may be negative. Timestamps are timezone-aware
UTC; naive ISO timestamps are interpreted as UTC. Unknown categories are
preserved in `external_category_id` for downstream unmapped-category handling.

## Exported adapter interface

```python
from app.partners.protocol import PartnerAdapter
from app.partners.registry import get_partner_adapter

alpha_adapter: PartnerAdapter = get_partner_adapter("alpha")
snapshot = alpha_adapter.normalize(alpha_payload)

beta_adapter = get_partner_adapter("beta")
beta_snapshot = beta_adapter.normalize(beta_payload)
```

Supported registry keys are `alpha` and `beta`. Both implement
`normalize(payload: object) -> CanonicalCatalogSnapshot`. Unsupported schema
versions raise `UnsupportedPartnerSchemaError` with
`PartnerFailureClassification.PERMANENT_SCHEMA_ERROR`.

## HTTP transport contract (Account 3)

```python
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
    total_timeout=30.0,
) as client:
    response = client.get_json()

snapshot = get_partner_adapter("alpha").normalize(response.payload)
```

`PartnerHttpClient` is synchronous and context-managed. Its endpoint is
configured server-side; `get_json()` accepts no URL or path argument. Remote
partner endpoints must use HTTPS; HTTP is allowed only for loopback simulators.
Redirects are not followed. The client uses explicit connect/read/write/pool
timeouts, reads decoded response bytes in bounded chunks before JSON parsing,
checks the content type and performs exactly one request. When `total_timeout` is supplied, connect, request-write and response-header
operations use their normal per-operation inactivity timeouts, each initially
capped by the configured budget. **These pre-body operations are not protected
by a continuously updated absolute deadline.** In particular, a peer that
trickles response-header bytes often enough to avoid the read-inactivity timeout
can keep header parsing alive beyond `total_timeout`; the client detects the
overrun only after HTTPX has finished reading the headers. A regression test
documents this detection-only behaviour.

After response headers arrive, the default HTTP/1.1 network stream applies the
current remaining monotonic budget to each blocking response-body socket read.
The client also checks the deadline before and after each streamed chunk and
around JSON parsing. This prevents a later body read from reusing the full
original read timeout after earlier body reads have consumed time.

This is deliberately a **best-effort budget check, not a hard wall-clock
deadline or cancellation guarantee**. It detects overruns after the
pre-response phase returns and constrains body reads on the default HTTP/1.1
transport, but it cannot asynchronously cancel an already-running connect,
write or response-header operation. Operating-system scheduling and lower-level
TLS behaviour may also cause a small overrun. Injected custom transports that
do not expose the default HTTPX/HTTPcore network stream receive the
monotonic before/after checks but may not provide per-socket-read enforcement.
Credentials, sensitive headers and response bodies are never logged.

Success returns `PartnerHttpResult(status_code, payload, content_type,
retry_after_seconds)`. Retry-After supports delta-seconds and HTTP-date values.
The client does not sleep or retry; Account 3 owns retry orchestration.

### Exception contract

| Exception | Classification | Retry guidance |
| --- | --- | --- |
| `PartnerTransportError` timeout/connection or HTTP 5xx | `TRANSIENT` | Caller may retry |
| `PartnerTransportError` HTTP 429 | `RATE_LIMITED` | Caller may defer using Retry-After |
| `PartnerTransportError` HTTP 401 | `AUTHENTICATION_FAILURE` | Fix credentials first |
| `PartnerTransportError` HTTP 403 | `AUTHORIZATION_FAILURE` | Fix permissions first |
| `PartnerTransportError` other non-2xx/redirect | `HTTP_ERROR` | Do not blindly retry |
| `PartnerMalformedResponseError` | `MALFORMED_RESPONSE` | Do not blindly retry |
| `PartnerPayloadError` | `MALFORMED_RESPONSE` | Reject invalid envelope |
| `UnsupportedPartnerSchemaError` | `PERMANENT_SCHEMA_ERROR` | Requires adapter update |

Every `PartnerError` exposes `message`, `classification`, optional
`status_code` and optional `retry_after_seconds`. The client does not expose
sensitive response material in exception strings.

## Simulated APIs

Account 3 imports the standalone router; the application route aggregator is
not modified by this PR.

```python
from app.partners.simulator_api import router as partner_simulator_router

api_router.include_router(partner_simulator_router)
```

Routes:

- `GET /demo/partners/alpha/catalog`
- `GET /demo/partners/beta/catalog`

The fixtures are deterministic. Merchant/store selectors accept only the
configured demo merchant and store; they do not create arbitrary entities.
Enumerated scenarios are `normal`, `timeout` (504), `rate_limited` (429 with
Retry-After), `unavailable` (503), `malformed_json` and `malformed_payload`.
There is no arbitrary status/body/URL injection route.

Local development enables the simulator by default. Staging requires explicit
`PARTNER_SIMULATORS_ENABLED=true` or `PARTNER_DEMO_MODE=true`. Production
settings reject either flag and return an empty simulator router.

## Partner settings

- `PARTNER_ALPHA_CATALOG_URL` and `PARTNER_BETA_CATALOG_URL`: server-configured endpoints (loopback HTTP or remote HTTPS).
- `PARTNER_CONNECT_TIMEOUT_SECONDS`: default 3.
- `PARTNER_READ_TIMEOUT_SECONDS`: default 10.
- `PARTNER_WRITE_TIMEOUT_SECONDS`: default 5.
- `PARTNER_POOL_TIMEOUT_SECONDS`: default 3.
- `PARTNER_RESPONSE_MAX_BYTES`: default 1 MiB.
- `PARTNER_SIMULATORS_ENABLED`: explicit simulator toggle.
- `PARTNER_DEMO_MODE`: explicit staging demo mode; forbidden in production.

## Offline tests

Run `pytest -q tests/partners`. Tests use committed JSON fixtures,
`httpx.MockTransport` and FastAPI `TestClient`. No external merchant service,
PostgreSQL or Redis is required for the focused partner test group.
