"""Validated application configuration for local, container and Render environments."""
from functools import lru_cache
from typing import List

from cryptography.fernet import Fernet
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

from app.utils.webhook_crypto_contract import parse_aes256_keyring


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8",
        case_sensitive=True, extra="ignore",
    )

    APP_NAME: str = "IntegrationHub"
    ENVIRONMENT: str = "development"
    DEBUG: bool = False
    API_V1_PREFIX: str = "/api/v1"

    DATABASE_URL_OVERRIDE: str | None = Field(default=None, validation_alias="DATABASE_URL")
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = Field(default=5432, ge=1, le=65535)
    POSTGRES_USER: str = "integrationhub"
    POSTGRES_PASSWORD: str = "integrationhub"
    POSTGRES_DB: str = "integrationhub"
    DATABASE_POOL_SIZE: int = Field(default=10, ge=1)
    DATABASE_MAX_OVERFLOW: int = Field(default=20, ge=0)
    DATABASE_POOL_RECYCLE_SECONDS: int = Field(default=1800, ge=60)

    @property
    def DATABASE_URL(self) -> str:
        if self.DATABASE_URL_OVERRIDE:
            parsed = make_url(self.DATABASE_URL_OVERRIDE)
            if parsed.drivername in {"postgres", "postgresql"}:
                parsed = parsed.set(drivername="postgresql+psycopg2")
            return parsed.render_as_string(hide_password=False)
        return URL.create(
            drivername="postgresql+psycopg2",
            username=self.POSTGRES_USER,
            password=self.POSTGRES_PASSWORD,
            host=self.POSTGRES_HOST,
            port=self.POSTGRES_PORT,
            database=self.POSTGRES_DB,
        ).render_as_string(hide_password=False)

    REDIS_URL: str = "redis://localhost:6379/0"
    REDIS_CACHE_TTL_SECONDS: int = Field(default=300, ge=1)

    JWT_SECRET_KEY: str = "CHANGE_ME_IN_PRODUCTION"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=15, ge=1)
    REFRESH_TOKEN_EXPIRE_DAYS: int = Field(default=7, ge=1)

    API_KEY_PREFIX: str = "ihub_"
    API_KEY_BYTE_LENGTH: int = Field(default=32, ge=16)

    WEBHOOK_ENCRYPTION_KEY: str = ""
    WEBHOOK_ENCRYPTION_KEY_PREVIOUS: list[str] = Field(default_factory=list)
    WEBHOOK_SECRET_ENCRYPTION_FORMAT: str = "fernet"
    WEBHOOK_AES256_GCM_ACTIVE_KEY_ID: str = ""
    WEBHOOK_AES256_GCM_KEYS: str = ""
    WEBHOOK_MAX_RETRY_ATTEMPTS: int = Field(default=5, ge=1, le=20)
    WEBHOOK_RETRY_BASE_DELAY_SECONDS: int = Field(default=10, ge=1)
    WEBHOOK_RETRY_MAX_DELAY_SECONDS: int = Field(default=3600, ge=1)
    WEBHOOK_DELIVERY_TIMEOUT_SECONDS: int = Field(default=10, ge=1, le=60)
    WEBHOOK_RESPONSE_BODY_MAX_BYTES: int = Field(default=4096, ge=256, le=65536)
    WEBHOOK_PROCESSING_LEASE_SECONDS: int = Field(default=300, ge=120)

    CATALOG_SYNC_OVERALL_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0, le=180)
    CATALOG_SYNC_LEASE_TTL_SECONDS: int = Field(default=300, ge=120, le=3600)
    CATALOG_SYNC_RECOVERY_INTERVAL_SECONDS: int = Field(default=60, ge=10, le=3600)
    CATALOG_SYNC_RECOVERY_BATCH_SIZE: int = Field(default=100, ge=1, le=1000)
    CATALOG_SYNC_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=5)
    CATALOG_SYNC_RETRY_BASE_DELAY_SECONDS: float = Field(default=0.25, gt=0, le=10)
    CATALOG_SYNC_RETRY_MAX_DELAY_SECONDS: float = Field(default=3.0, gt=0, le=30)

    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_WINDOW_SECONDS: int = Field(default=60, ge=1, le=3600)
    RATE_LIMIT_AUTH_PER_WINDOW: int = Field(default=10, ge=1)
    RATE_LIMIT_EVENT_PER_WINDOW: int = Field(default=120, ge=1)
    RATE_LIMIT_WEBHOOK_PER_WINDOW: int = Field(default=20, ge=1)

    METRICS_TOKEN: str = ""
    CORS_ALLOWED_ORIGINS: List[str] = Field(default_factory=lambda: ["http://localhost:3000"])
    LOG_LEVEL: str = "INFO"

    @field_validator("ENVIRONMENT")
    @classmethod
    def validate_environment(cls, value: str) -> str:
        allowed = {"development", "staging", "production"}
        if value not in allowed:
            raise ValueError(f"ENVIRONMENT must be one of {allowed}, got '{value}'")
        return value

    @field_validator("JWT_ALGORITHM")
    @classmethod
    def validate_jwt_algorithm(cls, value: str) -> str:
        if value not in {"HS256", "HS384", "HS512"}:
            raise ValueError("JWT_ALGORITHM must be a supported HMAC algorithm.")
        return value

    @field_validator("WEBHOOK_SECRET_ENCRYPTION_FORMAT")
    @classmethod
    def validate_webhook_encryption_format(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"fernet", "aes256gcm"}:
            raise ValueError("WEBHOOK_SECRET_ENCRYPTION_FORMAT must be fernet or aes256gcm.")
        return normalized

    @model_validator(mode="after")
    def validate_catalog_lease_settings(self) -> "Settings":
        if self.CATALOG_SYNC_LEASE_TTL_SECONDS < self.CATALOG_SYNC_OVERALL_TIMEOUT_SECONDS + 30:
            raise ValueError(
                "CATALOG_SYNC_LEASE_TTL_SECONDS must exceed the partner-fetch budget by at least 30 seconds."
            )
        return self

    @model_validator(mode="after")
    def validate_webhook_encryption_settings(self) -> "Settings":
        try:
            keyring = parse_aes256_keyring(self.WEBHOOK_AES256_GCM_KEYS)
        except ValueError as exc:
            raise ValueError("WEBHOOK_AES256_GCM_KEYS is invalid.") from exc

        active_key_id = self.WEBHOOK_AES256_GCM_ACTIVE_KEY_ID.strip()
        if active_key_id and active_key_id not in keyring:
            raise ValueError("WEBHOOK_AES256_GCM_ACTIVE_KEY_ID must exist in WEBHOOK_AES256_GCM_KEYS.")
        if self.WEBHOOK_SECRET_ENCRYPTION_FORMAT == "aes256gcm" and not active_key_id:
            raise ValueError("An active AES-GCM key ID is required when AES-GCM writes are enabled.")
        return self

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        if self.ENVIRONMENT == "production":
            if len(self.JWT_SECRET_KEY.encode("utf-8")) < 32 or self.JWT_SECRET_KEY == "CHANGE_ME_IN_PRODUCTION":
                raise ValueError("Production JWT_SECRET_KEY must be a unique value of at least 32 bytes.")
            if self.DEBUG:
                raise ValueError("DEBUG must be false in production.")
            database_url = make_url(self.DATABASE_URL)
            if not database_url.password or len(database_url.password.encode("utf-8")) < 16:
                raise ValueError("Production database credentials must include a password of at least 16 bytes.")
            try:
                Fernet(self.WEBHOOK_ENCRYPTION_KEY.encode("ascii"))
                for key in self.WEBHOOK_ENCRYPTION_KEY_PREVIOUS:
                    Fernet(key.encode("ascii"))
            except (ValueError, TypeError, UnicodeEncodeError) as exc:
                raise ValueError("Production Fernet keys must remain configured while Fernet envelopes may exist.") from exc
            if (
                self.WEBHOOK_SECRET_ENCRYPTION_FORMAT == "aes256gcm"
                and self.WEBHOOK_AES256_GCM_ACTIVE_KEY_ID not in parse_aes256_keyring(self.WEBHOOK_AES256_GCM_KEYS)
            ):
                raise ValueError("Production AES-GCM writes require the configured active key.")
            if len(self.METRICS_TOKEN.encode("utf-8")) < 32:
                raise ValueError("Production METRICS_TOKEN must contain at least 32 bytes.")
            if not self.CORS_ALLOWED_ORIGINS or "*" in self.CORS_ALLOWED_ORIGINS:
                raise ValueError("Production CORS_ALLOWED_ORIGINS must be an explicit non-local allowlist.")
            if any(origin.startswith(("http://localhost", "http://127.0.0.1")) for origin in self.CORS_ALLOWED_ORIGINS):
                raise ValueError("Production CORS_ALLOWED_ORIGINS must be an explicit non-local allowlist.")
        return self

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
