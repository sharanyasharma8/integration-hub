"""
Pydantic schemas for the APIKey resource.

APIKeyCreatedResponse is intentionally distinct from APIKeyResponse:
it is the *only* schema that ever carries the raw secret, and it is
only ever returned from the create/rotate endpoints at the moment of
generation. Every other read (list, get) uses APIKeyResponse, which
exposes only the non-secret prefix.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class APIKeyCreateRequest(BaseModel):
    name: str = Field(default="Default Key", min_length=1, max_length=255)


class APIKeyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    integration_id: uuid.UUID
    name: str
    key_prefix: str
    is_active: bool
    last_used_at: datetime | None
    created_at: datetime
    revoked_at: datetime | None


class APIKeyCreatedResponse(APIKeyResponse):
    raw_key: str = Field(
        description="The full API key secret. Shown only once — store it now, it cannot be retrieved again."
    )
