import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_database_url_escapes_reserved_password_characters():
    settings = Settings(
        _env_file=None,
        POSTGRES_HOST="db.internal",
        POSTGRES_USER="integration_user",
        POSTGRES_PASSWORD="p@ss:/word?#",
        POSTGRES_DB="integrations",
    )

    assert "p%40ss%3A%2Fword%3F%23@" in settings.DATABASE_URL
    assert "@db.internal:5432/integrations" in settings.DATABASE_URL


def test_production_rejects_local_cors_origins():
    with pytest.raises(ValidationError, match="non-local allowlist"):
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            DEBUG=False,
            JWT_SECRET_KEY="s" * 64,
            POSTGRES_PASSWORD="database-password-with-length",
            CORS_ALLOWED_ORIGINS=["http://localhost:3000"],
        )


def test_production_rejects_short_database_password():
    with pytest.raises(ValidationError, match="at least 16 bytes"):
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            DEBUG=False,
            JWT_SECRET_KEY="s" * 64,
            POSTGRES_PASSWORD="short",
            CORS_ALLOWED_ORIGINS=["https://app.example.com"],
        )
