"""Data access for webhook registrations and their transactional delivery outbox."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.webhook import Webhook
from app.models.webhook_delivery import DeliveryStatus, WebhookDelivery


class WebhookRepository:
    def __init__(self, db: Session):
        self.db = db

    def get_by_id_for_integration(self, webhook_id: uuid.UUID, integration_id: uuid.UUID) -> Webhook | None:
        return self.db.execute(
            select(Webhook).where(Webhook.id == webhook_id, Webhook.integration_id == integration_id)
        ).scalar_one_or_none()

    def get_by_id(self, webhook_id: uuid.UUID) -> Webhook | None:
        return self.db.get(Webhook, webhook_id)

    def list_for_integration(self, integration_id: uuid.UUID) -> list[Webhook]:
        return list(self.db.execute(select(Webhook).where(Webhook.integration_id == integration_id)).scalars())

    def list_active_for_event(self, integration_id: uuid.UUID, event_type: str) -> list[Webhook]:
        stmt = (
            select(Webhook)
            .where(
                Webhook.integration_id == integration_id,
                Webhook.event_type == event_type,
                Webhook.is_active.is_(True),
            )
            .order_by(Webhook.id)
        )
        return list(self.db.execute(stmt).scalars())

    def create(self, *, integration_id: uuid.UUID, target_url: str, event_type: str, signing_secret: str) -> Webhook:
        webhook = Webhook(
            integration_id=integration_id, target_url=target_url,
            event_type=event_type, signing_secret=signing_secret,
        )
        self.db.add(webhook)
        self.db.commit()
        self.db.refresh(webhook)
        return webhook

    def update_signing_secret(self, webhook: Webhook, value: str) -> None:
        webhook.signing_secret = value
        self.db.add(webhook)
        self.db.commit()

    def delete(self, webhook: Webhook) -> None:
        webhook.is_active = False
        self.db.add(webhook)
        self.db.commit()
        self.db.refresh(webhook)


class WebhookDeliveryRepository:
    def __init__(self, db: Session):
        self.db = db

    def get_by_id(self, delivery_id: uuid.UUID) -> WebhookDelivery | None:
        return self.db.get(WebhookDelivery, delivery_id)

    def list_for_webhook(self, webhook_id: uuid.UUID, limit: int, offset: int) -> tuple[list[WebhookDelivery], int]:
        base_stmt = select(WebhookDelivery).where(WebhookDelivery.webhook_id == webhook_id)
        total = self.db.execute(select(func.count()).select_from(base_stmt.subquery())).scalar_one()
        items = self.db.execute(
            base_stmt.order_by(WebhookDelivery.created_at.desc()).limit(limit).offset(offset)
        ).scalars().all()
        return list(items), total

    def create(
        self, *, webhook_id: uuid.UUID, event_type: str, payload: dict,
        attempt_number: int = 1, event_id: uuid.UUID | None = None,
        next_retry_at: datetime | None = None, commit: bool = True,
    ) -> WebhookDelivery:
        delivery = WebhookDelivery(
            webhook_id=webhook_id, event_type=event_type, payload=payload,
            attempt_number=attempt_number, event_id=event_id or uuid.uuid4(),
            next_retry_at=next_retry_at,
        )
        self.db.add(delivery)
        self.db.flush()
        if commit:
            self.db.commit()
            self.db.refresh(delivery)
        return delivery

    def create_or_get_idempotent(
        self, *, webhook_id: uuid.UUID, event_type: str, payload: dict,
        idempotency_key: str, event_id: uuid.UUID,
    ) -> tuple[WebhookDelivery, bool]:
        delivery_id = self.db.execute(
            pg_insert(WebhookDelivery)
            .values(
                id=uuid.uuid4(), event_id=event_id, webhook_id=webhook_id,
                event_type=event_type, payload=payload, idempotency_key=idempotency_key,
                status=DeliveryStatus.PENDING, attempt_number=1,
            )
            .on_conflict_do_nothing(index_elements=["webhook_id", "idempotency_key"])
            .returning(WebhookDelivery.id)
        ).scalar_one_or_none()
        if delivery_id is None:
            delivery = self.db.execute(
                select(WebhookDelivery).where(
                    WebhookDelivery.webhook_id == webhook_id,
                    WebhookDelivery.idempotency_key == idempotency_key,
                )
            ).scalar_one()
            return delivery, False
        return self.db.get(WebhookDelivery, delivery_id), True

    def claim_for_processing(self, delivery_id: uuid.UUID) -> bool:
        claimed = self.db.execute(
            update(WebhookDelivery)
            .where(
                WebhookDelivery.id == delivery_id,
                WebhookDelivery.status == DeliveryStatus.PENDING,
                WebhookDelivery.processing_started_at.is_(None),
            )
            .values(processing_started_at=datetime.now(timezone.utc))
            .returning(WebhookDelivery.id)
        ).scalar_one_or_none()
        self.db.commit()
        return claimed is not None

    def mark_result(
        self, delivery: WebhookDelivery, *, status: DeliveryStatus,
        response_status_code: int | None, response_body_snippet: str | None,
        error_message: str | None, duration_ms: int | None,
        delivered_at: datetime | None, next_retry_at: datetime | None,
        commit: bool = True,
    ) -> WebhookDelivery:
        delivery.status = status
        delivery.response_status_code = response_status_code
        delivery.response_body_snippet = response_body_snippet
        delivery.error_message = error_message
        delivery.duration_ms = duration_ms
        delivery.delivered_at = delivered_at
        delivery.next_retry_at = next_retry_at
        delivery.processing_started_at = None
        self.db.add(delivery)
        if commit:
            self.db.commit()
            self.db.refresh(delivery)
        else:
            self.db.flush()
        return delivery
