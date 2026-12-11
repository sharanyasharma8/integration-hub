from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.partners.settings import PartnerSettings
from app.partners.simulator_api import create_simulator_router


def client_for(settings: PartnerSettings) -> TestClient:
    app = FastAPI()
    app.include_router(create_simulator_router(settings))
    return TestClient(app)


def test_alpha_and_beta_simulators_return_different_deterministic_contracts() -> None:
    with client_for(PartnerSettings(ENVIRONMENT="development")) as client:
        alpha_first = client.get("/demo/partners/alpha/catalog")
        alpha_second = client.get("/demo/partners/alpha/catalog")
        beta = client.get("/demo/partners/beta/catalog")

    assert alpha_first.status_code == 200
    assert alpha_first.json() == alpha_second.json()
    assert beta.status_code == 200
    assert "merchant_id" in alpha_first.json()
    assert "items" in alpha_first.json()
    assert "merchant" in beta.json()
    assert "catalog" in beta.json()
    assert "items" not in beta.json()


def test_simulators_allow_only_their_configured_demo_merchant_and_store() -> None:
    with client_for(PartnerSettings(ENVIRONMENT="development")) as client:
        accepted = client.get(
            "/demo/partners/alpha/catalog",
            params={"merchant_id": "merchant-alpha-01", "store_id": "store-alpha-01"},
        )
        rejected = client.get(
            "/demo/partners/alpha/catalog",
            params={"merchant_id": "arbitrary-merchant"},
        )

    assert accepted.status_code == 200
    assert rejected.status_code == 404


def test_controlled_failure_scenarios_are_stable() -> None:
    with client_for(PartnerSettings(ENVIRONMENT="development")) as client:
        timeout = client.get("/demo/partners/alpha/catalog?scenario=timeout")
        limited = client.get("/demo/partners/beta/catalog?scenario=rate_limited")
        unavailable = client.get("/demo/partners/alpha/catalog?scenario=unavailable")
        malformed_json = client.get("/demo/partners/beta/catalog?scenario=malformed_json")
        malformed_payload = client.get("/demo/partners/alpha/catalog?scenario=malformed_payload")

    assert timeout.status_code == 504
    assert timeout.headers["x-simulator-failure"] == "timeout"
    assert limited.status_code == 429
    assert limited.headers["retry-after"] == "2"
    assert unavailable.status_code == 503
    assert malformed_json.status_code == 200
    assert malformed_json.text == '{"catalog": '
    assert malformed_payload.status_code == 200
    assert isinstance(malformed_payload.json()["items"], dict)


def test_simulator_routes_are_not_registered_in_production() -> None:
    with client_for(PartnerSettings(ENVIRONMENT="production")) as client:
        response = client.get("/demo/partners/alpha/catalog")

    assert response.status_code == 404


def test_staging_simulators_require_explicit_enablement() -> None:
    with client_for(
        PartnerSettings(ENVIRONMENT="staging", PARTNER_SIMULATORS_ENABLED=False)
    ) as disabled_client:
        disabled = disabled_client.get("/demo/partners/beta/catalog")

    with client_for(
        PartnerSettings(ENVIRONMENT="staging", PARTNER_DEMO_MODE=True)
    ) as enabled_client:
        enabled = enabled_client.get("/demo/partners/beta/catalog")

    assert disabled.status_code == 404
    assert enabled.status_code == 200
