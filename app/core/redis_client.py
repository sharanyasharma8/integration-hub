"""
Redis connection management.

A single process-wide connection pool is created here and imported
everywhere Redis is needed: response caching in services, and as the
broker for RQ background jobs (app/workers/). Centralizing this avoids
every module independently parsing REDIS_URL and opening its own pool.
"""

import json
from typing import Any

import redis

from app.core.config import settings

redis_pool = redis.ConnectionPool.from_url(
    settings.REDIS_URL,
    decode_responses=True,
    max_connections=50,
)


def get_redis_connection() -> redis.Redis:
    """Return a Redis client bound to the shared connection pool."""
    return redis.Redis(connection_pool=redis_pool)


def cache_get(key: str) -> Any | None:
    """Fetch and JSON-decode a cached value, or None on miss/absence."""
    client = get_redis_connection()
    raw = client.get(key)
    if raw is None:
        return None
    return json.loads(raw)


def cache_set(key: str, value: Any, ttl_seconds: int | None = None) -> None:
    """JSON-encode and store a value with an optional TTL override."""
    client = get_redis_connection()
    ttl = ttl_seconds if ttl_seconds is not None else settings.REDIS_CACHE_TTL_SECONDS
    client.set(key, json.dumps(value), ex=ttl)


def cache_delete(*keys: str) -> None:
    """Invalidate one or more cache keys. No-op if a key doesn't exist."""
    if not keys:
        return
    client = get_redis_connection()
    client.delete(*keys)
