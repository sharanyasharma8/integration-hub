from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import create_app


def test_metrics_requires_token_in_production(monkeypatch):
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "METRICS_TOKEN", "metrics-secret-long-enough-for-tests-123456")
    app = create_app()
    response = TestClient(app).get("/api/v1/metrics")
    assert response.status_code == 401
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
