"""
Webhook platform routes.

Deliberately mixes both authentication mechanisms in one router to
make the distinction concrete:
  - Registration, listing, deletion, delivery logs, and retry are
    actions a human User takes from a dashboard -> get_current_user.
  - Triggering an event is an action an Integration itself takes
    (e.g. "payroll run completed, notify subscribers") -> 
    get_current_integration via X-API-Key.
"""

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_integration, get_current_user
from app.models.integration import Integration
from app.models.user import User
from app.schemas.common import PaginatedResponse, PaginationMeta
from app.schemas.webhook import (
    TriggerEventRequest,
    WebhookCreateRequest,
    WebhookCreatedResponse,
    WebhookDeliveryResponse,
    WebhookResponse,
)
from app.services.webhook_service import WebhookService

router = APIRouter(tags=["Webhooks"])


@router.post(
    "/integrations/{integration_id}/webhooks",
    response_model=WebhookCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_webhook(
    integration_id: uuid.UUID,
    payload: WebhookCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WebhookCreatedResponse:
    service = WebhookService(db)
    webhook = service.create(
        integration_id=integration_id,
        owner_id=current_user.id,
        target_url=str(payload.target_url),
        event_type=payload.event_type,
    )
    return WebhookCreatedResponse.model_validate(webhook)


@router.get("/integrations/{integration_id}/webhooks", response_model=list[WebhookResponse])
def list_webhooks(
    integration_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[WebhookResponse]:
    service = WebhookService(db)
    webhooks = service.list_for_integration(integration_id=integration_id, owner_id=current_user.id)
    return [WebhookResponse.model_validate(w) for w in webhooks]


@router.delete(
    "/integrations/{integration_id}/webhooks/{webhook_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_webhook(
    integration_id: uuid.UUID,
    webhook_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    service = WebhookService(db)
    service.delete(integration_id=integration_id, owner_id=current_user.id, webhook_id=webhook_id)


@router.get(
    "/integrations/{integration_id}/webhooks/{webhook_id}/deliveries",
    response_model=PaginatedResponse[WebhookDeliveryResponse],
)
def list_deliveries(
    integration_id: uuid.UUID,
    webhook_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaginatedResponse[WebhookDeliveryResponse]:
    service = WebhookService(db)
    items, total = service.list_deliveries(
        integration_id=integration_id,
        owner_id=current_user.id,
        webhook_id=webhook_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[WebhookDeliveryResponse](
        items=[WebhookDeliveryResponse.model_validate(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.post(
    "/integrations/{integration_id}/webhooks/{webhook_id}/deliveries/{delivery_id}/retry",
    response_model=WebhookDeliveryResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def retry_delivery(
    integration_id: uuid.UUID,
    webhook_id: uuid.UUID,
    delivery_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WebhookDeliveryResponse:
    service = WebhookService(db)
    new_delivery = service.retry_delivery(
        integration_id=integration_id,
        owner_id=current_user.id,
        webhook_id=webhook_id,
        delivery_id=delivery_id,
    )
    return WebhookDeliveryResponse.model_validate(new_delivery)


@router.post("/events/trigger", status_code=status.HTTP_202_ACCEPTED)
def trigger_event(
    payload: TriggerEventRequest,
    integration: Integration = Depends(get_current_integration),
    db: Session = Depends(get_db),
) -> dict:
    """
    Machine-facing endpoint: an Integration (authenticated via its own
    API key) reports that an event occurred. Fans out asynchronously
    to every active webhook it has subscribed for that event_type.
    """
    service = WebhookService(db)
    deliveries = service.trigger_event(
        integration=integration, event_type=payload.event_type, payload=payload.payload
    )
    return {
        "event_type": payload.event_type,
        "deliveries_enqueued": len(deliveries),
        "delivery_ids": [str(d.id) for d in deliveries],
    }
