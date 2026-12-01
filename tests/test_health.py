from fastapi.testclient import TestClient

from app.core.database import get_db
from app.main import create_app


def test_liveness_does_not_require_database_or_redis():
    app = create_app()
    response = TestClient(app).get("/api/v1/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "alive"}
    assert response.headers.get("X-Request-ID")


def test_readiness_returns_503_without_exposing_database_exception(monkeypatch):
    import app.routes.v1.health as health

    class BrokenDB:
        def execute(self, query):
            raise RuntimeError("postgres password should never appear in response")

    def override_db():
        yield BrokenDB()

    monkeypatch.setattr(health, "get_redis_connection", lambda: type("Redis", (), {"ping": lambda self: True})())
    app = create_app()
    app.dependency_overrides[get_db] = override_db
    try:
        response = TestClient(app).get("/api/v1/health/ready")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json() == {
        "status": "unhealthy",
        "checks": {"database": "unreachable", "redis": "ok"},
    }
    assert "password" not in response.text
