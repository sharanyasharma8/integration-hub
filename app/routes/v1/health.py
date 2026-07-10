"""
Health check endpoint.

A real health check does more than return 200 unconditionally — it
verifies the two hard dependencies this service cannot function
without (PostgreSQL, Redis) are actually reachable. This is what a
load balancer or orchestrator (k8s liveness/readiness probe) should
be pointed at: an app that reports "healthy" while its database is
unreachable is worse than useless, it actively hides an outage.
"""

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.redis_client import get_redis_connection

router = APIRouter(tags=["Health"])


@router.get("/health")
def health_check(db: Session = Depends(get_db)) -> JSONResponse:
    checks = {"database": "unknown", "redis": "unknown"}
    healthy = True

    try:
        db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "unreachable"
        healthy = False

    try:
        get_redis_connection().ping()
        checks["redis"] = "ok"
    except Exception:
        checks["redis"] = "unreachable"
        healthy = False

    status_code = status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(
        status_code=status_code,
        content={"status": "healthy" if healthy else "unhealthy", "checks": checks},
    )
