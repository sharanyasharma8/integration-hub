"""Pydantic schemas for API keys. Raw secrets are returned only on create/rotate."""
import uuid
from datetime import datetime

from app.core.permissions import SUPPORTED_API_KEY_SCOPES
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.permissions import SUPPORTED_API_KEY_SCOPES


class APIKeyCreateRequest(BaseModel):
    name: str = Field(default="Default Key", min_length=1, max_length=255)
    scopes: list[str] = Field(default_factory=lambda: ["events:trigger"], min_length=1)

    @field_validator("scopes")
    @classmethod
    def validate_scopes(cls, scopes: list[str]) -> list[str]:
        normalized = list(dict.fromkeys(scope.strip() for scope in scopes))
        if not normalized or any(not scope for scope in normalized):
            raise ValueError("At least one non-empty API key scope is required.")
        unsupported = set(normalized) - SUPPORTED_API_KEY_SCOPES
        if unsupported:
            raise ValueError(f"Unsupported API key scope(s): {', '.join(sorted(unsupported))}")
        return normalized


class APIKeyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    integration_id: uuid.UUID
    name: str
    key_prefix: str
    scopes: list[str]
    is_active: bool
    last_used_at: datetime | None
    created_at: datetime
    revoked_at: datetime | None


class APIKeyCreatedResponse(APIKeyResponse):
    raw_key: str = Field(
        description="The full API key secret. Shown only once — store it now, it cannot be retrieved again."
    )
