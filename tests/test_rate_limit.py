import pytest
from fastapi import HTTPException
from redis.exceptions import ConnectionError as RedisConnectionError
from starlette.requests import Request

from app.core import rate_limit as limiter
from app.core.config import settings


def _request() -> Request:
    return Request({
        "type": "http", "method": "POST", "path": "/api/v1/auth/login",
        "headers": [], "client": ("203.0.113.10", 12345), "server": ("test", 80),
        "scheme": "http", "query_string": b"",
    })


def test_rate_limit_returns_429_and_retry_after(monkeypatch):
    class FakeRedis:
        def __init__(self):
            self.count = 0

        def eval(self, *args):
            self.count += 1
            return [self.count, 30]

    fake = FakeRedis()
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(limiter, "get_redis_connection", lambda: fake)
    dependency = limiter.rate_limit("unit", 1)
    dependency(_request())
    with pytest.raises(HTTPException) as raised:
        dependency(_request())
    assert raised.value.status_code == 429
    assert raised.value.headers["Retry-After"] == "30"


def test_rate_limit_fails_closed_in_production(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(
        limiter, "get_redis_connection",
        lambda: (_ for _ in ()).throw(RedisConnectionError("redis unavailable")),
    )
    try:
        with pytest.raises(HTTPException) as raised:
            limiter.rate_limit("unit", 1)(_request())
        assert raised.value.status_code == 503
    finally:
        monkeypatch.setattr(settings, "ENVIRONMENT", "development")
