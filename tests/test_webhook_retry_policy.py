from app.core.config import settings
from app.workers.webhook_delivery_job import is_retryable_status, retry_delay_seconds


def test_retry_policy_retries_transient_and_server_errors_only():
    assert is_retryable_status(408)
    assert is_retryable_status(425)
    assert is_retryable_status(429)
    assert is_retryable_status(500)
    assert is_retryable_status(503)
    assert not is_retryable_status(400)
    assert not is_retryable_status(401)
    assert not is_retryable_status(404)
    assert not is_retryable_status(302)


def test_retry_delay_uses_exponential_backoff_with_bounded_jitter(monkeypatch):
    monkeypatch.setattr(settings, "WEBHOOK_RETRY_BASE_DELAY_SECONDS", 10)
    monkeypatch.setattr(settings, "WEBHOOK_RETRY_MAX_DELAY_SECONDS", 3600)
    monkeypatch.setattr("app.workers.webhook_delivery_job.random.uniform", lambda low, high: low)
    assert retry_delay_seconds(1) == 5
    assert retry_delay_seconds(2) == 10
    monkeypatch.setattr("app.workers.webhook_delivery_job.random.uniform", lambda low, high: high)
    assert retry_delay_seconds(1) == 15
    assert retry_delay_seconds(20) == 3600
