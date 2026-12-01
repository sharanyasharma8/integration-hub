"""Durable outbox integration tests against the CI PostgreSQL service."""
import uuid
from datetime import datetime, timezone

import pytest

from app.core.database import SessionLocal
from app.models.integration import Integration
from app.models.user import User
from app.models.webhook import Webhook
from app.models.webhook_delivery import WebhookDelivery
from app.repositories.webhook_repository import WebhookDeliveryRepository
from app.workers.outbox_dispatcher import dispatch_pending_deliveries_once


def _create_pending_delivery() -> uuid.UUID:
    db = SessionLocal()
    try:
        user = User(email=f"{uuid.uuid4()}@example.test", hashed_password="test-hash", full_name="Outbox")
        db.add(user)
        db.flush()
        integration = Integration(owner_id=user.id, name="outbox test")
        db.add(integration)
        db.flush()
        webhook = Webhook(
            integration_id=integration.id,
            target_url="https://hooks.example.test",
            event_type="outbox.test",
            signing_secret="test-encrypted-placeholder",
        )
        db.add(webhook)
        db.flush()
        delivery = WebhookDeliveryRepository(db).create(
            webhook_id=webhook.id,
            event_type=webhook.event_type,
            payload={"a": 1},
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
        row = db.get(WebhookDelivery, delivery_id)
        if row is not None:
            db.delete(row)
            db.commit()
    finally:
        db.close()


def test_outbox_enqueue_persists_marker_and_avoids_duplicate_publish(monkeypatch):
    delivery_id = _create_pending_delivery()

    class FakeQueue:
        def __init__(self):
            self.jobs = []

        def enqueue(self, *args, **kwargs):
            self.jobs.append((args, kwargs))

        @property
        def count(self):
            return len(self.jobs)

    queue = FakeQueue()
    monkeypatch.setattr("app.workers.worker.get_delivery_queue", lambda: queue)
    try:
        assert dispatch_pending_deliveries_once() == 1
        assert dispatch_pending_deliveries_once() == 0
        assert len(queue.jobs) == 1
        assert queue.jobs[0][1]["job_id"].startswith(f"delivery-{delivery_id}-")

        db = SessionLocal()
        try:
            stored = db.get(WebhookDelivery, delivery_id)
            assert stored.queue_enqueued_at is not None
        finally:
            db.close()
    finally:
        _delete_delivery(delivery_id)


def test_outbox_enqueue_failure_rolls_back_marker_and_keeps_row_recoverable(monkeypatch):
    delivery_id = _create_pending_delivery()

    class BrokenQueue:
        @property
        def count(self):
            return 0

        def enqueue(self, *args, **kwargs):
            raise RuntimeError("Redis enqueue intentionally failed")

    monkeypatch.setattr("app.workers.worker.get_delivery_queue", lambda: BrokenQueue())
    try:
        with pytest.raises(RuntimeError, match="intentionally failed"):
            dispatch_pending_deliveries_once()

        db = SessionLocal()
        try:
            stored = db.get(WebhookDelivery, delivery_id)
            assert stored.queue_enqueued_at is None
            assert stored.status.value == "pending"
        finally:
            db.close()
    finally:
        # Do not leak this intentionally pending row into the next test.
        _delete_delivery(delivery_id)


def test_outbox_only_selects_due_pending_rows(monkeypatch):
    delivery_id = _create_pending_delivery()
    db = SessionLocal()
    try:
        delivery = db.get(WebhookDelivery, delivery_id)
        delivery.next_retry_at = datetime(2099, 1, 1, tzinfo=timezone.utc)
        db.commit()
    finally:
        db.close()

    class FakeQueue:
        count = 0

        def enqueue(self, *args, **kwargs):
            raise AssertionError("future retry row must not be enqueued")

    monkeypatch.setattr("app.workers.worker.get_delivery_queue", lambda: FakeQueue())
    try:
        assert dispatch_pending_deliveries_once() == 0
    finally:
        _delete_delivery(delivery_id)
