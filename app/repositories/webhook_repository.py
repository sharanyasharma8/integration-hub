"""
Data access layer for Webhook and WebhookDelivery entities.
"""

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.webhook import Webhook
from app.models.webhook_delivery import DeliveryStatus, WebhookDelivery


class WebhookRepository:
    def __init__(self, db: Session):
        self.db = db

    def get_by_id_for_integration(
        self, webhook_id: uuid.UUID, integration_id: uuid.UUID
    ) -> Webhook | None:
        stmt = select(Webhook).where(
            Webhook.id == webhook_id, Webhook.integration_id == integration_id
        )
        return self.db.execute(stmt).scalar_one_or_none()

    def get_by_id(self, webhook_id: uuid.UUID) -> Webhook | None:
        return self.db.get(Webhook, webhook_id)

    def list_for_integration(self, integration_id: uuid.UUID) -> list[Webhook]:
        stmt = select(Webhook).where(Webhook.integration_id == integration_id)
        return list(self.db.execute(stmt).scalars().all())

    def list_active_for_event(self, integration_id: uuid.UUID, event_type: str) -> list[Webhook]:
        stmt = select(Webhook).where(
            Webhook.integration_id == integration_id,
            Webhook.event_type == event_type,
            Webhook.is_active.is_(True),
        )
        return list(self.db.execute(stmt).scalars().all())

    def create(
        self, *, integration_id: uuid.UUID, target_url: str, event_type: str, signing_secret: str
    ) -> Webhook:
        webhook = Webhook(
            integration_id=integration_id,
            target_url=target_url,
            event_type=event_type,
            signing_secret=signing_secret,
        )
        self.db.add(webhook)
        self.db.commit()
        self.db.refresh(webhook)
        return webhook

    def delete(self, webhook: Webhook) -> None:
        # Preserve delivery history: hard-deleting the webhook cascades and
        # erases every attempt row. DELETE therefore deactivates the endpoint.
        webhook.is_active = False
        self.db.add(webhook)
        self.db.commit()
        self.db.refresh(webhook)


class WebhookDeliveryRepository:
    def __init__(self, db: Session):
        self.db = db

    def get_by_id(self, delivery_id: uuid.UUID) -> WebhookDelivery | None:
        return self.db.get(WebhookDelivery, delivery_id)

    def list_for_webhook(
        self, webhook_id: uuid.UUID, limit: int, offset: int
    ) -> tuple[list[WebhookDelivery], int]:
        base_stmt = select(WebhookDelivery).where(WebhookDelivery.webhook_id == webhook_id)
        total = self.db.execute(
            select(func.count()).select_from(base_stmt.subquery())
        ).scalar_one()
        stmt = base_stmt.order_by(WebhookDelivery.created_at.desc()).limit(limit).offset(offset)
        items = self.db.execute(stmt).scalars().all()
        return list(items), total

    def create(
        self, *, webhook_id: uuid.UUID, event_type: str, payload: dict, attempt_number: int = 1
    ) -> WebhookDelivery:
        delivery = WebhookDelivery(
            webhook_id=webhook_id,
            event_type=event_type,
            payload=payload,
            attempt_number=attempt_number,
        )
        self.db.add(delivery)
        self.db.commit()
        self.db.refresh(delivery)
        return delivery

    def mark_result(
        self,
        delivery: WebhookDelivery,
        *,
        status: DeliveryStatus,
        response_status_code: int | None,
        response_body_snippet: str | None,
        error_message: str | None,
        duration_ms: int | None,
        delivered_at: datetime | None,
        next_retry_at: datetime | None,
    ) -> WebhookDelivery:
        delivery.status = status
        delivery.response_status_code = response_status_code
        delivery.response_body_snippet = response_body_snippet
        delivery.error_message = error_message
        delivery.duration_ms = duration_ms
        delivery.delivered_at = delivered_at
        delivery.next_retry_at = next_retry_at
        self.db.add(delivery)
        self.db.commit()
        self.db.refresh(delivery)
        return delivery
