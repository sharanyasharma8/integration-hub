"""
Aggregates every v1 route module into a single APIRouter, mounted once
in app/main.py under the versioned prefix (/api/v1). Adding a new
route module means adding one include_router line here — main.py
itself never needs to change.
"""

from fastapi import APIRouter

from app.routes.v1 import api_keys, auth, health, integrations, webhooks

api_router = APIRouter()

api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(integrations.router)
api_router.include_router(api_keys.router)
api_router.include_router(webhooks.router)
