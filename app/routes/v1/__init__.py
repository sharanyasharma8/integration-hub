"""Aggregate versioned API routes."""
from fastapi import APIRouter

from app.routes.v1 import api_keys, auth, catalog, health, integrations, metrics, webhooks

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(metrics.router)
api_router.include_router(auth.router)
api_router.include_router(integrations.router)
api_router.include_router(api_keys.router)
api_router.include_router(webhooks.router)
api_router.include_router(catalog.router)

# Account 2 owns the partner simulator implementation. Import it when the
# partner package is integrated; the main branch remains importable before PR #10.
try:
    from app.partners.simulator_api import router as partner_simulator_router
except ModuleNotFoundError as exc:
    if exc.name not in {"app.partners", "app.partners.simulator_api"}:
        raise
else:
    api_router.include_router(partner_simulator_router)
