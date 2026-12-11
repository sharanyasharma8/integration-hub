"""PostgreSQL-backed worker test for bounded webhook retry exhaustion."""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.integration import Integration
from app.models.user import User
from app.models.webhook import Webhook
from app.models.webhook_delivery import DeliveryStatus, WebhookDelivery
from app.repositories.webhook_repository import WebhookDeliveryRepository
from app.workers.webhook_delivery_job import deliver_webhook


def _create_pending_delivery() -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    db = SessionLocal()
    try:
        user = User(
            email=f"{uuid.uuid4()}@example.com",
            hashed_password="test-hash",
            full_name="Retry exhaustion test",
        )
        db.add(user)
        db.flush()

        integration = Integration(owner_id=user.id, name="retry exhaustion test")
        db.add(integration)
        db.flush()

        webhook = Webhook(
            integration_id=integration.id,
            target_url="https://receiver.example.com/hooks",
            event_type="catalog.changed",
            signing_secret="encrypted-secret-placeholder",
        )
        db.add(webhook)
        db.flush()

        delivery = WebhookDeliveryRepository(db).create(
            webhook_id=webhook.id,
            event_type="catalog.changed",
            payload={"catalog_version": 7},
            commit=False,
        )
        identifiers = user.id, webhook.id, delivery.id
        db.commit()
        return identifiers
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _delete_seed(user_id: uuid.UUID) -> None:
    db = SessionLocal()
    try:
        user = db.get(User, user_id)
        if user is not None:
            db.delete(user)
            db.commit()
    finally:
        db.close()


def test_retry_budget_exhaustion_stops_after_configured_attempts(monkeypatch):
    monkeypatch.setattr(settings, "WEBHOOK_MAX_RETRY_ATTEMPTS", 2)
    monkeypatch.setattr(
        "app.workers.webhook_delivery_job.resolve_public_http_url",
        lambda _url, require_https: ["93.184.216.34"],
    )
    monkeypatch.setattr(
        "app.workers.webhook_delivery_job.decrypt_signing_secret",
        lambda *_args, **_kwargs: "controlled-signing-secret",
    )
    monkeypatch.setattr(
        "app.workers.webhook_delivery_job.pinned_post",
        lambda *_args, **_kwargs: (503, "controlled temporary receiver failure"),
    )

    user_id, webhook_id, initial_delivery_id = _create_pending_delivery()
    try:
        # First controlled 503 records a failed attempt and persists attempt 2.
        deliver_webhook(str(initial_delivery_id))

        db = SessionLocal()
        try:
            attempts = list(
                db.execute(
                    select(WebhookDelivery)
                    .where(WebhookDelivery.webhook_id == webhook_id)
                    .order_by(WebhookDelivery.attempt_number)
                ).scalars()
            )
            assert len(attempts) == 2
            first, second = attempts
            assert first.id == initial_delivery_id
            assert first.status is DeliveryStatus.FAILED
            assert first.attempt_number == 1
            assert first.next_retry_at is not None
            assert second.status is DeliveryStatus.PENDING
            assert second.attempt_number == 2
            assert second.event_id == first.event_id
            assert second.next_retry_at == first.next_retry_at
            second_id = second.id

            # Advance the scheduled retry without sleeping or depending on wall time.
            db.execute(
                update(WebhookDelivery)
                .where(WebhookDelivery.id == second_id)
                .values(next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1))
            )
            db.commit()
        finally:
            db.close()

        # Second 503 reaches the configured limit and must not create attempt 3.
        deliver_webhook(str(second_id))

        db = SessionLocal()
        try:
            attempts = list(
                db.execute(
                    select(WebhookDelivery)
                    .where(WebhookDelivery.webhook_id == webhook_id)
                    .order_by(WebhookDelivery.attempt_number)
                ).scalars()
            )
            assert len(attempts) == 2
            first, second = attempts
            assert first.status is DeliveryStatus.FAILED
            assert second.status is DeliveryStatus.EXHAUSTED
            assert second.attempt_number == 2
            assert second.response_status_code == 503
            assert second.next_retry_at is None
            assert second.event_id == first.event_id
        finally:
            db.close()
    finally:
        _delete_seed(user_id)
