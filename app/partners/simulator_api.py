"""Opt-in FastAPI routes for local external-partner API simulations.

Account 3 includes the exported router beside catalog routes. No central route
aggregator is modified in this workstream.
"""

from __future__ import annotations

from copy import deepcopy
from enum import Enum

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import JSONResponse

from app.partners.settings import PartnerSettings, get_partner_settings
from app.partners.simulators import alpha_catalog_payload, beta_catalog_payload


class FailureScenario(str, Enum):
    NORMAL = "normal"
    TIMEOUT = "timeout"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"
    MALFORMED_JSON = "malformed_json"
    MALFORMED_PAYLOAD = "malformed_payload"


def create_simulator_router(
    partner_settings: PartnerSettings | None = None,
) -> APIRouter:
    config = partner_settings or get_partner_settings()
    router = APIRouter(prefix="/demo/partners", tags=["partner-simulators"])

    # An empty router is returned in production or when explicitly disabled.
    if not config.simulators_enabled:
        return router

    def scenario_response(
        scenario: FailureScenario,
        *,
        payload: dict,
        partner_name: str,
    ) -> Response:
        if scenario == FailureScenario.TIMEOUT:
            return JSONResponse(
                status_code=504,
                content={"error": f"{partner_name} simulator gateway timeout"},
                headers={"X-Simulator-Failure": "timeout"},
            )
        if scenario == FailureScenario.RATE_LIMITED:
            return JSONResponse(
                status_code=429,
                content={"error": f"{partner_name} simulator rate limit"},
                headers={"Retry-After": "2"},
            )
        if scenario == FailureScenario.UNAVAILABLE:
            return JSONResponse(
                status_code=503,
                content={"error": f"{partner_name} simulator unavailable"},
            )
        if scenario == FailureScenario.MALFORMED_JSON:
            return Response(
                content=b'{"catalog": ',
                status_code=200,
                media_type="application/json",
            )
        if scenario == FailureScenario.MALFORMED_PAYLOAD:
            broken = deepcopy(payload)
            if partner_name == "alpha":
                broken["items"] = {"not": "an array"}
            else:
                broken["catalog"]["products"] = {"not": "an array"}
            return JSONResponse(status_code=200, content=broken)
        return JSONResponse(status_code=200, content=payload)

    @router.get("/alpha/catalog")
    def alpha_catalog(
        scenario: FailureScenario = Query(default=FailureScenario.NORMAL),
        merchant_id: str | None = Query(default=None, max_length=64),
        store_id: str | None = Query(default=None, max_length=64),
    ) -> Response:
        payload = alpha_catalog_payload()
        if merchant_id not in {None, payload["merchant_id"]}:
            raise HTTPException(status_code=404, detail="Unknown demo merchant.")
        if store_id not in {None, payload["store_id"]}:
            raise HTTPException(status_code=404, detail="Unknown demo store.")
        return scenario_response(scenario, payload=payload, partner_name="alpha")

    @router.get("/beta/catalog")
    def beta_catalog(
        scenario: FailureScenario = Query(default=FailureScenario.NORMAL),
        merchant_id: str | None = Query(default=None, max_length=64),
        store_id: str | None = Query(default=None, max_length=64),
    ) -> Response:
        payload = beta_catalog_payload()
        if merchant_id not in {None, payload["merchant"]["id"]}:
            raise HTTPException(status_code=404, detail="Unknown demo merchant.")
        if store_id not in {None, payload["location"]["id"]}:
            raise HTTPException(status_code=404, detail="Unknown demo store.")
        return scenario_response(scenario, payload=payload, partner_name="beta")

    return router


# Account 3 may include this preconfigured router in the central route aggregator.
router = create_simulator_router()
