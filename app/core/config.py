"""
Application configuration.

All environment-dependent values (secrets, connection strings, tunable
policy values like token lifetimes and retry limits) are declared here
and nowhere else. Every other module in the application must import
`settings` from this file rather than reading os.environ directly.

Why Pydantic BaseSettings instead of plain os.getenv():
- Type coercion + validation happens once, at process startup.
- A missing or malformed required variable raises immediately, with a
  clear error, instead of surfacing as a confusing runtime bug later
  (e.g. "int() argument must be a string" three services deep).
- IDE autocomplete and static type checking work on `settings.<field>`.
"""

from functools import lru_cache
from typing import List

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Centralized application settings, populated from environment
    variables (or a local .env file during development).
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # ------------------------------------------------------------------
    # General app metadata
    # ------------------------------------------------------------------
    APP_NAME: str = "IntegrationHub"
    ENVIRONMENT: str = Field(default="development")  # development | staging | production
    DEBUG: bool = Field(default=False)
    API_V1_PREFIX: str = "/api/v1"

    # ------------------------------------------------------------------
    # Database
    # ------------------------------------------------------------------
    DATABASE_URL: str = Field(
        default="postgresql+psycopg2://integrationhub:integrationhub@localhost:5432/integrationhub",
        description="SQLAlchemy connection string for PostgreSQL.",
    )
    DATABASE_POOL_SIZE: int = Field(default=10)
    DATABASE_MAX_OVERFLOW: int = Field(default=20)

    # ------------------------------------------------------------------
    # Redis (used for both caching and the RQ job queue)
    # ------------------------------------------------------------------
    REDIS_URL: str = Field(default="redis://localhost:6379/0")
    REDIS_CACHE_TTL_SECONDS: int = Field(default=300)

    # ------------------------------------------------------------------
    # JWT / Auth
    # ------------------------------------------------------------------
    JWT_SECRET_KEY: str = Field(
        default="CHANGE_ME_IN_PRODUCTION",
        description="HMAC signing secret for JWTs. Must be overridden in every real deployment.",
    )
    JWT_ALGORITHM: str = Field(default="HS256")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=15)
    REFRESH_TOKEN_EXPIRE_DAYS: int = Field(default=7)

    # ------------------------------------------------------------------
    # API Keys
    # ------------------------------------------------------------------
    API_KEY_PREFIX: str = Field(
        default="ihub_",
        description="Human-recognizable prefix so keys are identifiable in logs/UIs, e.g. ihub_live_xxx.",
    )
    API_KEY_BYTE_LENGTH: int = Field(default=32)

    # ------------------------------------------------------------------
    # Webhooks
    # ------------------------------------------------------------------
    WEBHOOK_MAX_RETRY_ATTEMPTS: int = Field(default=5)
    WEBHOOK_RETRY_BASE_DELAY_SECONDS: int = Field(default=10)
    WEBHOOK_DELIVERY_TIMEOUT_SECONDS: int = Field(default=10)

    # ------------------------------------------------------------------
    # CORS
    # ------------------------------------------------------------------
    CORS_ALLOWED_ORIGINS: List[str] = Field(default_factory=lambda: ["*"])

    # ------------------------------------------------------------------
    # Logging
    # ------------------------------------------------------------------
    LOG_LEVEL: str = Field(default="INFO")

    @field_validator("ENVIRONMENT")
    @classmethod
    def validate_environment(cls, value: str) -> str:
        allowed = {"development", "staging", "production"}
        if value not in allowed:
            raise ValueError(f"ENVIRONMENT must be one of {allowed}, got '{value}'")
        return value

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == "production"


@lru_cache
def get_settings() -> Settings:
    """
    Returns a cached Settings instance.

    lru_cache ensures the environment is parsed and validated exactly
    once per process, and every subsequent call (from any module)
    receives the same object rather than re-parsing os.environ.
    """
    return Settings()


settings = get_settings()
