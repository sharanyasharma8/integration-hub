"""Aggregate versioned API routes."""
from fastapi import APIRouter

from app.routes.v1 import api_keys, auth, catalog, device_telemetry, health, integrations, metrics, webhooks

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(metrics.router)
api_router.include_router(auth.router)
api_router.include_router(integrations.router)
api_router.include_router(api_keys.router)
api_router.include_router(webhooks.router)
api_router.include_router(catalog.router)
api_router.include_router(device_telemetry.router)
