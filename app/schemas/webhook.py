"""
Pydantic schemas for Webhook registration and WebhookDelivery logs.
"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from app.models.webhook_delivery import DeliveryStatus


class WebhookCreateRequest(BaseModel):
    target_url: HttpUrl
    event_type: str = Field(min_length=1, max_length=255)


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
    """
    Body for the machine-facing endpoint an Integration calls (via
    API key auth) to fire an event, which enqueues delivery to every
    active webhook subscribed to that event_type.
    """

    event_type: str = Field(min_length=1, max_length=255)
    payload: dict[str, Any]


class WebhookDeliveryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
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
