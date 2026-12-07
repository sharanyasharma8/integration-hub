"""Data access for webhook registrations and their transactional delivery outbox."""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.webhook import Webhook
from app.models.webhook_delivery import DeliveryStatus, WebhookDelivery
from app.utils.hmac_signer import PAYLOAD_FORMAT_VERSION, serialize_payload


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
        next_retry_at: datetime | None = None, payload_body: bytes | None = None,
        payload_format_version: int = PAYLOAD_FORMAT_VERSION, commit: bool = True,
    ) -> WebhookDelivery:
        body = payload_body if payload_body is not None else serialize_payload(payload)
        delivery = WebhookDelivery(
            webhook_id=webhook_id, event_type=event_type, payload=payload,
            payload_body=body, payload_format_version=payload_format_version,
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
        payload_body: bytes | None = None,
        payload_format_version: int = PAYLOAD_FORMAT_VERSION,
    ) -> tuple[WebhookDelivery, bool]:
        body = payload_body if payload_body is not None else serialize_payload(payload)
        delivery_id = self.db.execute(
            pg_insert(WebhookDelivery)
            .values(
                id=uuid.uuid4(), event_id=event_id, webhook_id=webhook_id,
                event_type=event_type, payload=payload, payload_body=body,
                payload_format_version=payload_format_version,
                idempotency_key=idempotency_key,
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

    def claim_for_processing(
        self, delivery_id: uuid.UUID, *, lease_seconds: int
    ) -> uuid.UUID | None:
        """Atomically claim a due attempt and return its fencing token.

        A tokenless row may still be owned by a worker from the pre-lease
        implementation. Its processing_started_at timestamp is honoured until
        that legacy lease window has elapsed.
        """
        now = datetime.now(timezone.utc)
        legacy_stale_before = now - timedelta(seconds=lease_seconds)
        lease_token = uuid.uuid4()
        legacy_claimable = and_(
            WebhookDelivery.lease_token.is_(None),
            or_(
                WebhookDelivery.lease_expires_at.is_(None),
                WebhookDelivery.lease_expires_at <= now,
            ),
            or_(
                WebhookDelivery.processing_started_at.is_(None),
                WebhookDelivery.processing_started_at <= legacy_stale_before,
            ),
        )
        expired_token_claimable = and_(
            WebhookDelivery.lease_token.is_not(None),
            or_(
                WebhookDelivery.lease_expires_at.is_(None),
                WebhookDelivery.lease_expires_at <= now,
            ),
        )
        try:
            claimed_id = self.db.execute(
                update(WebhookDelivery)
                .where(
                    WebhookDelivery.id == delivery_id,
                    WebhookDelivery.status == DeliveryStatus.PENDING,
                    or_(WebhookDelivery.next_retry_at.is_(None), WebhookDelivery.next_retry_at <= now),
                    or_(legacy_claimable, expired_token_claimable),
                )
                .values(
                    processing_started_at=now,
                    lease_token=lease_token,
                    lease_expires_at=now + timedelta(seconds=lease_seconds),
                )
                .returning(WebhookDelivery.id)
                .execution_options(synchronize_session=False)
            ).scalar_one_or_none()
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return lease_token if claimed_id is not None else None

    def mark_result(
        self, delivery: WebhookDelivery, *, lease_token: uuid.UUID,
        status: DeliveryStatus, response_status_code: int | None,
        response_body_snippet: str | None, error_message: str | None,
        duration_ms: int | None, delivered_at: datetime | None,
        next_retry_at: datetime | None, commit: bool = True,
    ) -> bool:
        """Persist a result only while this worker still owns the lease."""
        try:
            updated_id = self.db.execute(
                update(WebhookDelivery)
                .where(
                    WebhookDelivery.id == delivery.id,
                    WebhookDelivery.status == DeliveryStatus.PENDING,
                    WebhookDelivery.lease_token == lease_token,
                )
                .values(
                    status=status,
                    response_status_code=response_status_code,
                    response_body_snippet=response_body_snippet,
                    error_message=error_message,
                    duration_ms=duration_ms,
                    delivered_at=delivered_at,
                    next_retry_at=next_retry_at,
                    processing_started_at=None,
                    lease_token=None,
                    lease_expires_at=None,
                )
                .returning(WebhookDelivery.id)
                .execution_options(synchronize_session=False)
            ).scalar_one_or_none()
            if updated_id is None:
                self.db.rollback()
                return False
            if commit:
                self.db.commit()
            return True
        except Exception:
            self.db.rollback()
            raise
