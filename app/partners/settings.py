"""Partner endpoint and simulator settings.

Partner endpoints are deployment configuration, never request parameters. HTTP
is accepted only for loopback simulator endpoints; remote partner endpoints
must use HTTPS.
"""

from __future__ import annotations

from functools import lru_cache
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class PartnerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    ENVIRONMENT: str = "development"
    PARTNER_ALPHA_CATALOG_URL: str = "http://127.0.0.1:8000/demo/partners/alpha/catalog"
    PARTNER_BETA_CATALOG_URL: str = "http://127.0.0.1:8000/demo/partners/beta/catalog"
    PARTNER_CONNECT_TIMEOUT_SECONDS: float = Field(default=3.0, gt=0, le=30)
    PARTNER_READ_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0, le=120)
    PARTNER_WRITE_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0, le=30)
    PARTNER_POOL_TIMEOUT_SECONDS: float = Field(default=3.0, gt=0, le=30)
    PARTNER_RESPONSE_MAX_BYTES: int = Field(default=1_048_576, ge=1024, le=10_485_760)
    PARTNER_SIMULATORS_ENABLED: bool = False
    PARTNER_DEMO_MODE: bool = False

    @field_validator("ENVIRONMENT")
    @classmethod
    def validate_environment(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"development", "staging", "production"}:
            raise ValueError("ENVIRONMENT must be development, staging or production.")
        return normalized

    @field_validator("PARTNER_ALPHA_CATALOG_URL", "PARTNER_BETA_CATALOG_URL")
    @classmethod
    def validate_partner_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Partner catalog URLs must be absolute HTTP(S) URLs.")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Partner catalog URLs cannot contain credentials, query strings or fragments.")
        if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("Non-loopback partner endpoints must use HTTPS.")
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError("Partner URL port is invalid.")
        return value.rstrip("/")

    @model_validator(mode="after")
    def validate_environment_safety(self) -> "PartnerSettings":
        if self.ENVIRONMENT == "production" and (
            self.PARTNER_DEMO_MODE or self.PARTNER_SIMULATORS_ENABLED
        ):
            raise ValueError("Partner simulators and demo mode are not permitted in production.")
        return self

    @property
    def simulators_enabled(self) -> bool:
        if self.ENVIRONMENT == "production":
            return False
        if self.PARTNER_DEMO_MODE or self.PARTNER_SIMULATORS_ENABLED:
            return True
        # Local development is the only environment where the simulator is
        # enabled by default. An explicit false remains an effective opt-out.
        return (
            self.ENVIRONMENT == "development"
            and "PARTNER_SIMULATORS_ENABLED" not in self.model_fields_set
        )


@lru_cache
def get_partner_settings() -> PartnerSettings:
    return PartnerSettings()
