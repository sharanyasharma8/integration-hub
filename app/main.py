"""
Application entrypoint.

Run with: uvicorn app.main:app --host 0.0.0.0 --port 8000

This module's only job is composition: it does not define business
logic, routes, or models itself. It wires together everything built
in prior modules — config, logging, middleware, exception handling,
and the versioned router — into a single FastAPI app instance.
"""

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.core.logging_config import configure_logging
from app.middleware.exception_handlers import register_exception_handlers
from app.middleware.request_logging import RequestLoggingMiddleware
from app.routes.v1 import api_router

configure_logging()
logger = logging.getLogger("integrationhub.startup")


def create_app() -> FastAPI:
    if settings.is_production and settings.JWT_SECRET_KEY == "CHANGE_ME_IN_PRODUCTION":
        # Fail loudly at startup rather than silently running an
        # insecure production deployment. This is the kind of guardrail
        # that catches a misconfigured deploy before it ships traffic.
        raise RuntimeError(
            "JWT_SECRET_KEY is still set to its insecure default while "
            "ENVIRONMENT=production. Refusing to start."
        )

    app = FastAPI(
        title=settings.APP_NAME,
        description=(
            "IntegrationHub — a platform for registering, authenticating, "
            "and operating third-party integrations, with API key "
            "management and a webhook delivery pipeline with retries."
        ),
        version="1.0.0",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(RequestLoggingMiddleware)

    register_exception_handlers(app)

    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    # Partner simulators are local development endpoints, intentionally mounted
    # at the root so the server-configured /demo/partners/... URLs resolve.
    try:
        from app.partners.simulator_api import router as partner_simulator_router
    except ModuleNotFoundError as exc:
        if exc.name not in {"app.partners", "app.partners.simulator_api"}:
            raise
    else:
        app.include_router(partner_simulator_router)

    @app.on_event("startup")
    async def on_startup() -> None:
        logger.info(
            "IntegrationHub starting up",
            extra={"extra_fields": {"environment": settings.ENVIRONMENT}},
        )

    return app


app = create_app()
