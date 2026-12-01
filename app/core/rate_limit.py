"""Redis-backed fixed-window rate limiting using an atomic Lua script."""
import hashlib
from collections.abc import Callable

from fastapi import HTTPException, Request, status
from redis.exceptions import RedisError

from app.core.config import settings
from app.core.redis_client import get_redis_connection

_INCREMENT_SCRIPT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
local ttl = redis.call('TTL', KEYS[1])
return {count, ttl}
"""


def rate_limit(namespace: str, limit: int) -> Callable:
    """Return a sync FastAPI dependency scoped by client IP or hashed API key."""
    def dependency(request: Request) -> None:
        if not settings.RATE_LIMIT_ENABLED:
            return
        api_key = request.headers.get("X-API-Key")
        identity = api_key if api_key else (request.client.host if request.client else "unknown")
        digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        key = f"ihub:rate:{namespace}:{digest}"
        try:
            count, ttl = get_redis_connection().eval(
                _INCREMENT_SCRIPT, 1, key, settings.RATE_LIMIT_WINDOW_SECONDS
            )
        except RedisError as exc:
            if settings.is_production:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Rate limiting is temporarily unavailable.",
                ) from exc
            return

        if int(count) > limit:
            retry_after = max(1, int(ttl))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Try again shortly.",
                headers={"Retry-After": str(retry_after)},
            )

    return dependency
