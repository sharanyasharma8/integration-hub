"""Liveness and readiness probes with non-sensitive dependency status."""
from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session
from redis.exceptions import RedisError

from app.core.database import get_db
from app.core.redis_client import get_redis_connection

router = APIRouter(tags=["Health"])


@router.get("/health/live")
def liveness() -> dict[str, str]:
    return {"status": "alive"}


@router.get("/health/ready")
@router.get("/health")
def readiness(db: Session = Depends(get_db)) -> JSONResponse:
    checks = {"database": "ok", "redis": "ok"}
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        checks["database"] = "unreachable"
    try:
        get_redis_connection().ping()
    except RedisError:
        checks["redis"] = "unreachable"

    healthy = all(value == "ok" for value in checks.values())
    return JSONResponse(
        status_code=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"status": "healthy" if healthy else "unhealthy", "checks": checks},
    )
