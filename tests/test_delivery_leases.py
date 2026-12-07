"""PostgreSQL integration tests for fenced webhook-delivery leases."""
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update

from app.core.database import SessionLocal
from app.models.integration import Integration
from app.models.user import User
from app.models.webhook import Webhook
from app.models.webhook_delivery import DeliveryStatus, WebhookDelivery
from app.repositories.webhook_repository import WebhookDeliveryRepository
from app.workers.webhook_delivery_job import _record_failure


def _create_pending_delivery() -> uuid.UUID:
    db = SessionLocal()
    try:
        user = User(
            email=f"{uuid.uuid4()}@example.test",
            hashed_password="test-hash",
            full_name="Lease test",
        )
        db.add(user)
        db.flush()
        integration = Integration(owner_id=user.id, name="lease test")
        db.add(integration)
        db.flush()
        webhook = Webhook(
            integration_id=integration.id,
            target_url="https://hooks.example.test",
            event_type="lease.test",
            signing_secret="test-encrypted-placeholder",
        )
        db.add(webhook)
        db.flush()
        delivery = WebhookDeliveryRepository(db).create(
            webhook_id=webhook.id,
            event_type=webhook.event_type,
            payload={"value": 1},
        )
        delivery_id = delivery.id
        db.commit()
        return delivery_id
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _delete_delivery(delivery_id: uuid.UUID) -> None:
    db = SessionLocal()
    try:
        delivery = db.get(WebhookDelivery, delivery_id)
        if delivery is None:
            return
        webhook = db.get(Webhook, delivery.webhook_id)
        integration = db.get(Integration, webhook.integration_id)
        user = db.get(User, integration.owner_id)
        db.delete(delivery)
        db.flush()
        db.delete(webhook)
        db.flush()
        db.delete(integration)
        db.flush()
        db.delete(user)
        db.commit()
    finally:
        db.close()


def _claim(delivery_id: uuid.UUID, *, lease_seconds: int = 300) -> uuid.UUID | None:
    db = SessionLocal()
    try:
        return WebhookDeliveryRepository(db).claim_for_processing(
            delivery_id, lease_seconds=lease_seconds
        )
    finally:
        db.close()


def _mark_success(db, delivery_id: uuid.UUID, lease_token: uuid.UUID) -> bool:
    delivery = WebhookDeliveryRepository(db).get_by_id(delivery_id)
    assert delivery is not None
    return WebhookDeliveryRepository(db).mark_result(
        delivery,
        lease_token=lease_token,
        status=DeliveryStatus.SUCCESS,
        response_status_code=204,
        response_body_snippet="accepted",
        error_message=None,
        duration_ms=12,
        delivered_at=datetime.now(timezone.utc),
        next_retry_at=None,
    )


def test_simultaneous_workers_cannot_claim_the_same_delivery():
    delivery_id = _create_pending_delivery()
    try:
        with ThreadPoolExecutor(max_workers=8) as executor:
            futures = [
                executor.submit(_claim, delivery_id)
                for _ in range(8)
            ]
            tokens = [future.result(timeout=20) for future in futures]

        active_tokens = [token for token in tokens if token is not None]
        assert len(active_tokens) == 1
        assert isinstance(active_tokens[0], uuid.UUID)

        db = SessionLocal()
        try:
            stored = db.get(WebhookDelivery, delivery_id)
            assert stored is not None
            assert stored.lease_token == active_tokens[0]
            assert stored.lease_expires_at is not None
            assert stored.lease_expires_at > datetime.now(timezone.utc)
        finally:
            db.close()
    finally:
        _delete_delivery(delivery_id)


def test_only_the_current_lease_token_can_complete_a_delivery():
    delivery_id = _create_pending_delivery()
    try:
        lease_token = _claim(delivery_id)
        assert lease_token is not None
        stale_token = uuid.uuid4()

        db = SessionLocal()
        try:
            delivery = WebhookDeliveryRepository(db).get_by_id(delivery_id)
            assert delivery is not None
            assert not WebhookDeliveryRepository(db).mark_result(
                delivery,
                lease_token=stale_token,
                status=DeliveryStatus.SUCCESS,
                response_status_code=204,
                response_body_snippet="stale",
                error_message=None,
                duration_ms=1,
                delivered_at=datetime.now(timezone.utc),
                next_retry_at=None,
            )
        finally:
            db.close()

        db = SessionLocal()
        try:
            stored = db.get(WebhookDelivery, delivery_id)
            assert stored is not None
            assert stored.status is DeliveryStatus.PENDING
            assert stored.lease_token == lease_token
            assert _mark_success(db, delivery_id, lease_token)
        finally:
            db.close()

        db = SessionLocal()
        try:
            stored = db.get(WebhookDelivery, delivery_id)
            assert stored is not None
            assert stored.status is DeliveryStatus.SUCCESS
            assert stored.lease_token is None
            assert stored.lease_expires_at is None
            assert stored.processing_started_at is None
        finally:
            db.close()
    finally:
        _delete_delivery(delivery_id)


def test_expired_lease_takeover_fences_the_previous_worker():
    delivery_id = _create_pending_delivery()
    try:
        first_token = _claim(delivery_id)
        assert first_token is not None

        db = SessionLocal()
        try:
            db.execute(
                update(WebhookDelivery)
                .where(WebhookDelivery.id == delivery_id)
                .values(lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
            )
            db.commit()
        finally:
            db.close()

        second_token = _claim(delivery_id)
        assert second_token is not None
        assert second_token != first_token

        db = SessionLocal()
        try:
            delivery = WebhookDeliveryRepository(db).get_by_id(delivery_id)
            assert delivery is not None
            assert not WebhookDeliveryRepository(db).mark_result(
                delivery,
                lease_token=first_token,
                status=DeliveryStatus.SUCCESS,
                response_status_code=204,
                response_body_snippet="late result",
                error_message=None,
                duration_ms=1,
                delivered_at=datetime.now(timezone.utc),
                next_retry_at=None,
            )
            assert _mark_success(db, delivery_id, second_token)
        finally:
            db.close()

        db = SessionLocal()
        try:
            stored = db.get(WebhookDelivery, delivery_id)
            assert stored is not None
            assert stored.status is DeliveryStatus.SUCCESS
            assert stored.response_body_snippet == "accepted"
        finally:
            db.close()
    finally:
        _delete_delivery(delivery_id)


def test_legacy_timestamp_blocks_claim_until_its_old_lease_is_stale():
    delivery_id = _create_pending_delivery()
    try:
        db = SessionLocal()
        try:
            db.execute(
                update(WebhookDelivery)
                .where(WebhookDelivery.id == delivery_id)
                .values(processing_started_at=datetime.now(timezone.utc))
            )
            db.commit()
        finally:
            db.close()

        assert _claim(delivery_id, lease_seconds=300) is None

        db = SessionLocal()
        try:
            db.execute(
                update(WebhookDelivery)
                .where(WebhookDelivery.id == delivery_id)
                .values(processing_started_at=datetime.now(timezone.utc) - timedelta(seconds=301))
            )
            db.commit()
        finally:
            db.close()

        assert _claim(delivery_id, lease_seconds=300) is not None
    finally:
        _delete_delivery(delivery_id)


def test_stale_worker_cannot_create_a_retry_after_lease_takeover(monkeypatch):
    delivery_id = _create_pending_delivery()
    old_db = SessionLocal()
    try:
        old_repo = WebhookDeliveryRepository(old_db)
        old_token = old_repo.claim_for_processing(delivery_id, lease_seconds=300)
        assert old_token is not None
        old_delivery = old_repo.get_by_id(delivery_id)
        assert old_delivery is not None

        recovery_db = SessionLocal()
        try:
            recovery_db.execute(
                update(WebhookDelivery)
                .where(WebhookDelivery.id == delivery_id)
                .values(lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
            )
            recovery_db.commit()
        finally:
            recovery_db.close()

        new_token = _claim(delivery_id)
        assert new_token is not None
        assert new_token != old_token

        _record_failure(
            old_db,
            old_repo,
            old_delivery,
            lease_token=old_token,
            response_status_code=503,
            response_body_snippet="unavailable",
            error_message="temporary failure",
            duration_ms=5,
            retryable=True,
        )
    finally:
        old_db.close()

    try:
        db = SessionLocal()
        try:
            rows = db.execute(
                select(WebhookDelivery).where(WebhookDelivery.id == delivery_id)
            ).scalars().all()
            assert len(rows) == 1
            assert rows[0].status is DeliveryStatus.PENDING
            assert rows[0].lease_token == new_token
            assert db.execute(
                select(func.count()).select_from(WebhookDelivery).where(
                    WebhookDelivery.webhook_id == rows[0].webhook_id
                )
            ).scalar_one() == 1
        finally:
            db.close()
    finally:
        _delete_delivery(delivery_id)



def test_future_retry_cannot_be_claimed_before_its_due_time():
    delivery_id = _create_pending_delivery()
    try:
        db = SessionLocal()
        try:
            db.execute(
                update(WebhookDelivery)
                .where(WebhookDelivery.id == delivery_id)
                .values(next_retry_at=datetime.now(timezone.utc) + timedelta(minutes=5))
            )
            db.commit()
        finally:
            db.close()

        assert _claim(delivery_id) is None

        db = SessionLocal()
        try:
            db.execute(
                update(WebhookDelivery)
                .where(WebhookDelivery.id == delivery_id)
                .values(next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1))
            )
            db.commit()
        finally:
            db.close()

        assert _claim(delivery_id) is not None
    finally:
        _delete_delivery(delivery_id)
