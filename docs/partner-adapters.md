# Partner adapters and simulator interface

## Scope

The partner package contains two independent external API contracts, reusable
HTTP transport, deterministic validation/normalization and local demo routes.
It does not persist catalog data, schedule ingestion or implement retries.
Account 3 owns retry orchestration and ingestion. Account 1 owns the canonical
DTO in app/schemas/catalog.py.

## Exported Python interface

- app.partners.protocol.PartnerAdapter: structural adapter protocol with
  partner_type and normalize(payload).
- app.partners.alpha.PartnerAlphaAdapter: supports alpha-v1.
- app.partners.beta.PartnerBetaAdapter: supports beta-v2.
- app.partners.registry.get_partner_adapter(partner_type): resolves alpha/beta.
- app.partners.registry.register_partner_adapter(adapter, replace=False):
  explicit extension point for another adapter.
- app.partners.client.PartnerHttpClient: performs one bounded GET request to
  one configured catalog URL. get_json() returns PartnerHttpResult.
- app.partners.client.PartnerHttpResult: status_code, payload, content_type
  and retry_after_seconds.
- app.partners.errors.PartnerError and PartnerFailureClassification: typed
  error contract for transport and adapter failures.
- app.partners.simulator_api.router: opt-in simulator router for Account 3 to
  mount beside catalog routes. The route aggregator is intentionally unchanged.

Example:

    from app.partners.registry import get_partner_adapter
    from app.partners.client import PartnerHttpClient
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
        response = client.get_json()

    snapshot = get_partner_adapter("alpha").normalize(response.payload)

The HTTP client accepts no URL argument at request time. Its endpoint is
constructed from validated application configuration; HTTP is restricted to
loopback and remote partner endpoints must use HTTPS. Redirects are disabled,
response bytes are bounded before JSON decoding, and sensitive headers/body
content are never logged. The client is synchronous and is safe to call from a
worker thread. It performs exactly one request and does not retry.

## Canonical DTO dependency

The adapter lazily imports
app.schemas.catalog.CanonicalCatalogSnapshot and calls model_validate with the
normalized snapshot mapping. No duplicate canonical model is implemented in
this package.

The normalized mapping contains partner_type, merchant_id, store_id,
schema_version, catalog_updated_at, products, errors and raw_payload.
Products contain partner_product_id, name, description, Decimal price,
currency, availability, category, updated_at, present_fields, raw_record,
variants and modifier_groups. Variants and modifier options retain partner IDs,
Decimal prices/adjustments, currency, field presence and original raw records.
Record errors contain code, message, record_index, partner_record_id, field,
severity and raw_record.

The audited main baseline does not yet contain app/schemas/catalog.py. Adapter
unit tests inject a snapshot factory to exercise partner parsing independently;
production calls remain deliberately blocked with a clear RuntimeError until
Account 1's canonical DTO is present. The final integration must reconcile the
mapping above with Account 1's actual DTO fields without adding a second model.

## Failure classification

| Condition | Exception / classification | Retry orchestration |
|---|---|---|
| Connect/read/write/pool timeout | PartnerTransportError / transient | Account 3 may retry |
| Connection or protocol failure | PartnerTransportError / transient | Account 3 may retry |
| HTTP 429 | PartnerTransportError / rate_limited; Retry-After exposed | Account 3 may defer/retry |
| HTTP 500–599 (including 503) | PartnerTransportError / transient | Account 3 may retry |
| HTTP 401 | PartnerTransportError / authentication_failure | Do not retry until credentials change |
| HTTP 403 | PartnerTransportError / authorization_failure | Do not retry until permissions change |
| Other non-2xx status, including redirects | PartnerTransportError / http_error | Permanent unless caller policy says otherwise |
| Non-JSON body, malformed JSON or oversized body | PartnerMalformedResponseError / malformed_response | Do not blindly retry |
| Invalid partner envelope | PartnerPayloadError / malformed_response | Do not blindly retry |
| Unsupported schema version | UnsupportedPartnerSchemaError / permanent_schema_error | Do not retry |

Retry-After accepts delta-seconds or HTTP-date and is returned as a non-negative
number of seconds. The client does not sleep or schedule retries.

## Local simulator routes

Account 3 can mount the exported router:

    from app.partners.simulator_api import router as partner_simulator_router
    api_router.include_router(partner_simulator_router)

This work does not alter the central route aggregator. Local development enables
the routes by default. Staging requires explicit PARTNER_SIMULATORS_ENABLED=true
or PARTNER_DEMO_MODE=true. Production settings reject either flag and never
register the routes.

- GET /demo/partners/alpha/catalog
- GET /demo/partners/beta/catalog

Optional merchant_id/store_id query values are accepted only when they match
the fixed demo merchant/store. Controlled scenarios are normal, timeout (HTTP
504), rate_limited (HTTP 429 with Retry-After), unavailable (HTTP 503),
malformed_json and malformed_payload. There is no arbitrary status/body/URL
injection endpoint.

Partner settings:

- PARTNER_ALPHA_CATALOG_URL
- PARTNER_BETA_CATALOG_URL
- PARTNER_CONNECT_TIMEOUT_SECONDS (default 3)
- PARTNER_READ_TIMEOUT_SECONDS (default 10)
- PARTNER_WRITE_TIMEOUT_SECONDS (default 5)
- PARTNER_POOL_TIMEOUT_SECONDS (default 3)
- PARTNER_RESPONSE_MAX_BYTES (default 1 MiB)
- PARTNER_SIMULATORS_ENABLED (defaults off outside local development)
- PARTNER_DEMO_MODE (defaults false; forbidden in production)

## Tests

Run:

    pytest -q tests/partners

The tests use JSON fixtures and httpx.MockTransport or FastAPI TestClient. No
external merchant service, database or Redis instance is required.
