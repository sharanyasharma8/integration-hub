"""
Application configuration.

Every environment-dependent value lives here. Production startup rejects
unsafe authentication, database, and CORS defaults rather than deploying them.
"""

from functools import lru_cache
from typing import List

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    APP_NAME: str = "IntegrationHub"
    ENVIRONMENT: str = Field(default="development")
    DEBUG: bool = Field(default=False)
    API_V1_PREFIX: str = "/api/v1"

    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = Field(default=5432, ge=1, le=65535)
    POSTGRES_USER: str = "integrationhub"
    POSTGRES_PASSWORD: str = "integrationhub"
    POSTGRES_DB: str = "integrationhub"
    DATABASE_POOL_SIZE: int = Field(default=10, ge=1)
    DATABASE_MAX_OVERFLOW: int = Field(default=20, ge=0)

    @property
    def DATABASE_URL(self) -> str:
        """Build a correctly escaped SQLAlchemy URL from discrete credentials."""
        return URL.create(
            drivername="postgresql+psycopg2",
            username=self.POSTGRES_USER,
            password=self.POSTGRES_PASSWORD,
            host=self.POSTGRES_HOST,
            port=self.POSTGRES_PORT,
            database=self.POSTGRES_DB,
        ).render_as_string(hide_password=False)

    REDIS_URL: str = Field(default="redis://localhost:6379/0")
    REDIS_CACHE_TTL_SECONDS: int = Field(default=300, ge=1)

    JWT_SECRET_KEY: str = Field(
        default="CHANGE_ME_IN_PRODUCTION",
        description="HMAC signing secret for JWTs.",
    )
    JWT_ALGORITHM: str = Field(default="HS256")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=15, ge=1)
    REFRESH_TOKEN_EXPIRE_DAYS: int = Field(default=7, ge=1)

    API_KEY_PREFIX: str = Field(default="ihub_")
    API_KEY_BYTE_LENGTH: int = Field(default=32, ge=16)

    WEBHOOK_MAX_RETRY_ATTEMPTS: int = Field(default=5, ge=1)
    WEBHOOK_RETRY_BASE_DELAY_SECONDS: int = Field(default=10, ge=1)
    WEBHOOK_DELIVERY_TIMEOUT_SECONDS: int = Field(default=10, ge=1)

    CORS_ALLOWED_ORIGINS: List[str] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )

    LOG_LEVEL: str = Field(default="INFO")

    @field_validator("ENVIRONMENT")
    @classmethod
    def validate_environment(cls, value: str) -> str:
        allowed = {"development", "staging", "production"}
        if value not in allowed:
            raise ValueError(f"ENVIRONMENT must be one of {allowed}, got '{value}'")
        return value

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        if self.ENVIRONMENT == "production":
            if len(self.JWT_SECRET_KEY.encode("utf-8")) < 32:
                raise ValueError("Production JWT_SECRET_KEY must contain at least 32 bytes.")
            if self.JWT_SECRET_KEY == "CHANGE_ME_IN_PRODUCTION":
                raise ValueError("Production JWT_SECRET_KEY must not use the example value.")
            if self.DEBUG:
                raise ValueError("DEBUG must be false in production.")
            if len(self.POSTGRES_PASSWORD.encode("utf-8")) < 16:
                raise ValueError("Production POSTGRES_PASSWORD must contain at least 16 bytes.")
            local_origins = ("http://localhost", "http://127.0.0.1")
            has_local_origin = any(
                origin.startswith(local_origins) for origin in self.CORS_ALLOWED_ORIGINS
            )
            if not self.CORS_ALLOWED_ORIGINS or "*" in self.CORS_ALLOWED_ORIGINS or has_local_origin:
                raise ValueError("Production CORS_ALLOWED_ORIGINS must be an explicit non-local allowlist.")
        return self

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
