import base64

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_database_url_escapes_reserved_password_characters(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    configured = Settings(
        _env_file=None,
        POSTGRES_HOST="db.internal",
        POSTGRES_USER="integration_user",
        POSTGRES_PASSWORD="p@ss:/word?#",
        POSTGRES_DB="integrations",
    )
    assert "p%40ss%3A%2Fword%3F%23@" in configured.DATABASE_URL
    assert "@db.internal:5432/integrations" in configured.DATABASE_URL


def test_render_database_url_is_normalized_and_escaped(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    configured = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://integration_user:p%40ss%3A%2Fword%3F%23@db.internal:5432/integrations",
    )
    assert configured.DATABASE_URL.startswith("postgresql+psycopg2://")
    assert "p%40ss%3A%2Fword%3F%23@" in configured.DATABASE_URL


def test_production_rejects_local_cors_origins(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError, match="non-local allowlist|explicit allowlist"):
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            DEBUG=False,
            JWT_SECRET_KEY="s" * 64,
            POSTGRES_PASSWORD="database-password-with-length",
            WEBHOOK_ENCRYPTION_KEY="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
            METRICS_TOKEN="metrics-token-with-at-least-32-bytes",
            CORS_ALLOWED_ORIGINS=["http://localhost:3000"],
        )


def test_production_rejects_short_database_password(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError, match="at least 16 bytes"):
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            DEBUG=False,
            JWT_SECRET_KEY="s" * 64,
            POSTGRES_PASSWORD="short",
            WEBHOOK_ENCRYPTION_KEY="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
            METRICS_TOKEN="metrics-token-with-at-least-32-bytes",
            CORS_ALLOWED_ORIGINS=["https://app.example.com"],
        )


def test_production_rejects_missing_metrics_token(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError, match="METRICS_TOKEN"):
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            DEBUG=False,
            JWT_SECRET_KEY="s" * 64,
            POSTGRES_PASSWORD="database-password-with-length",
            WEBHOOK_ENCRYPTION_KEY="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
            CORS_ALLOWED_ORIGINS=["https://app.example.com"],
        )


def test_aes_gcm_writer_requires_active_key_and_accepts_java_keyring_format():
    key = base64.b64encode(b"K" * 32).decode("ascii")
    configured = Settings(
        _env_file=None,
        WEBHOOK_SECRET_ENCRYPTION_FORMAT="aes256gcm",
        WEBHOOK_AES256_GCM_ACTIVE_KEY_ID="active",
        WEBHOOK_AES256_GCM_KEYS=f"active={key};previous={key}",
    )
    assert configured.WEBHOOK_SECRET_ENCRYPTION_FORMAT == "aes256gcm"


def test_aes_gcm_writer_rejects_missing_active_key():
    key = base64.b64encode(b"K" * 32).decode("ascii")
    with pytest.raises(ValidationError, match="active AES-GCM key ID"):
        Settings(
            _env_file=None,
            WEBHOOK_SECRET_ENCRYPTION_FORMAT="aes256gcm",
            WEBHOOK_AES256_GCM_KEYS=f"old={key}",
        )


def test_aes_gcm_keyring_rejects_duplicate_key_ids_and_invalid_key_sizes():
    key = base64.b64encode(b"K" * 32).decode("ascii")
    short_key = base64.b64encode(b"short").decode("ascii")
    with pytest.raises(ValidationError, match="WEBHOOK_AES256_GCM_KEYS"):
        Settings(
            _env_file=None,
            WEBHOOK_AES256_GCM_KEYS=f"active={key};active={key}",
        )
    with pytest.raises(ValidationError, match="WEBHOOK_AES256_GCM_KEYS"):
        Settings(
            _env_file=None,
            WEBHOOK_AES256_GCM_KEYS=f"active={short_key}",
        )

def test_catalog_lease_ttl_must_exceed_fetch_budget_with_margin():
    with pytest.raises(
        ValidationError,
        match="CATALOG_SYNC_LEASE_TTL_SECONDS must exceed",
    ):
        Settings(
            _env_file=None,
            CATALOG_SYNC_OVERALL_TIMEOUT_SECONDS=180,
            CATALOG_SYNC_LEASE_TTL_SECONDS=200,
        )

    configured = Settings(
        _env_file=None,
        CATALOG_SYNC_OVERALL_TIMEOUT_SECONDS=180,
        CATALOG_SYNC_LEASE_TTL_SECONDS=240,
    )
    assert configured.CATALOG_SYNC_LEASE_TTL_SECONDS == 240
