"""Human webhook management and API-key-authenticated event trigger routes."""
import uuid

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.deps import get_current_integration, get_current_user
from app.core.rate_limit import rate_limit
from app.models.integration import Integration
from app.models.user import User
from app.schemas.common import PaginatedResponse, PaginationMeta
from app.schemas.webhook import (
    TriggerEventRequest, WebhookCreateRequest, WebhookCreatedResponse,
    WebhookDeliveryResponse, WebhookResponse,
)
from app.services.webhook_service import WebhookService

router = APIRouter(tags=["Webhooks"])


@router.post(
    "/integrations/{integration_id}/webhooks",
    response_model=WebhookCreatedResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("webhook:create", settings.RATE_LIMIT_WEBHOOK_PER_WINDOW))],
)
def create_webhook(
    integration_id: uuid.UUID, payload: WebhookCreateRequest,
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
) -> WebhookCreatedResponse:
    webhook, signing_secret = WebhookService(db).create(
        integration_id=integration_id, owner_id=current_user.id,
        target_url=str(payload.target_url), event_type=payload.event_type,
    )
    return WebhookCreatedResponse(
        **WebhookResponse.model_validate(webhook).model_dump(),
        signing_secret=signing_secret,
    )


@router.get("/integrations/{integration_id}/webhooks", response_model=list[WebhookResponse])
def list_webhooks(
    integration_id: uuid.UUID, current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[WebhookResponse]:
    rows = WebhookService(db).list_for_integration(
        integration_id=integration_id, owner_id=current_user.id,
    )
    return [WebhookResponse.model_validate(row) for row in rows]


@router.delete("/integrations/{integration_id}/webhooks/{webhook_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_webhook(
    integration_id: uuid.UUID, webhook_id: uuid.UUID,
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
) -> None:
    WebhookService(db).delete(
        integration_id=integration_id, owner_id=current_user.id, webhook_id=webhook_id,
    )


@router.get(
    "/integrations/{integration_id}/webhooks/{webhook_id}/deliveries",
    response_model=PaginatedResponse[WebhookDeliveryResponse],
)
def list_deliveries(
    integration_id: uuid.UUID, webhook_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=100), offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
) -> PaginatedResponse[WebhookDeliveryResponse]:
    items, total = WebhookService(db).list_deliveries(
        integration_id=integration_id, owner_id=current_user.id,
        webhook_id=webhook_id, limit=limit, offset=offset,
    )
    return PaginatedResponse[WebhookDeliveryResponse](
        items=[WebhookDeliveryResponse.model_validate(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.post(
    "/integrations/{integration_id}/webhooks/{webhook_id}/deliveries/{delivery_id}/retry",
    response_model=WebhookDeliveryResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(rate_limit("webhook:retry", settings.RATE_LIMIT_WEBHOOK_PER_WINDOW))],
)
def retry_delivery(
    integration_id: uuid.UUID, webhook_id: uuid.UUID, delivery_id: uuid.UUID,
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
) -> WebhookDeliveryResponse:
    delivery = WebhookService(db).retry_delivery(
        integration_id=integration_id, owner_id=current_user.id,
        webhook_id=webhook_id, delivery_id=delivery_id,
    )
    return WebhookDeliveryResponse.model_validate(delivery)


@router.post(
    "/events/trigger",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(rate_limit("events:trigger", settings.RATE_LIMIT_EVENT_PER_WINDOW))],
)
def trigger_event(
    payload: TriggerEventRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=255),
    integration: Integration = Depends(get_current_integration),
    db: Session = Depends(get_db),
) -> dict:
    deliveries = WebhookService(db).trigger_event(
        integration=integration, event_type=payload.event_type,
        payload=payload.payload, idempotency_key=idempotency_key,
    )
    # Keep the old field for existing clients; rows are persisted to the outbox
    # here, then published to RQ by the background dispatcher.
    return {
        "event_type": payload.event_type,
        "deliveries_created": len(deliveries),
        "deliveries_enqueued": len(deliveries),
        "delivery_ids": [str(delivery.id) for delivery in deliveries],
        "event_ids": list(dict.fromkeys(str(delivery.event_id) for delivery in deliveries)),
    }
