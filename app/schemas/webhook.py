"""Pydantic schemas for webhook registration and delivery logs."""
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

from app.core.config import settings
from app.models.webhook_delivery import DeliveryStatus
from app.utils.url_safety import validate_public_http_url

_EVENT_TYPE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:-]*$"


class WebhookCreateRequest(BaseModel):
    target_url: HttpUrl
    event_type: str = Field(min_length=1, max_length=255, pattern=_EVENT_TYPE_PATTERN)

    @field_validator("target_url")
    @classmethod
    def target_must_be_public(cls, value: HttpUrl) -> HttpUrl:
        validate_public_http_url(str(value), require_https=settings.is_production)
        return value


class WebhookResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    integration_id: uuid.UUID
    target_url: str
    event_type: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


class TriggerEventRequest(BaseModel):
    event_type: str = Field(min_length=1, max_length=255, pattern=_EVENT_TYPE_PATTERN)
    payload: dict[str, Any]


class WebhookDeliveryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    event_id: uuid.UUID
    webhook_id: uuid.UUID
    event_type: str
    status: DeliveryStatus
    attempt_number: int
    response_status_code: int | None
    error_message: str | None
    duration_ms: int | None
    created_at: datetime
    delivered_at: datetime | None
    next_retry_at: datetime | None


class WebhookCreatedResponse(WebhookResponse):
    """Creation response exposes the signing secret exactly once."""
    signing_secret: str
