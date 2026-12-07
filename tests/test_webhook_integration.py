"""PostgreSQL integration tests for event idempotency and delivery history."""
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from app.core.database import SessionLocal
from app.exceptions.custom_exceptions import ConflictError
from app.models.integration import Integration
from app.models.user import User
from app.models.webhook import Webhook
from app.models.webhook_delivery import WebhookDelivery
from app.repositories.webhook_repository import WebhookDeliveryRepository
from app.services.webhook_service import WebhookService


def _create_integration_with_webhooks(count: int = 1) -> tuple[uuid.UUID, list[uuid.UUID]]:
    db = SessionLocal()
    try:
        user = User(
            email=f"{uuid.uuid4()}@example.test",
            hashed_password="test-hash",
            full_name="Test User",
        )
        db.add(user)
        db.flush()
        integration = Integration(owner_id=user.id, name="integration test")
        db.add(integration)
        db.flush()
        webhook_ids = []
        for index in range(count):
            webhook = Webhook(
                integration_id=integration.id,
                target_url=f"https://hooks-{index}.example.test/events",
                event_type="test.created",
                signing_secret="test-encrypted-placeholder",
            )
            db.add(webhook)
            db.flush()
            webhook_ids.append(webhook.id)
        integration_id = integration.id
        db.commit()
        return integration_id, webhook_ids
    finally:
        db.close()


def _idempotent_insert(
    webhook_id: uuid.UUID, idem_key: str
) -> tuple[uuid.UUID, uuid.UUID, bool]:
    db = SessionLocal()
    try:
        delivery, created = WebhookDeliveryRepository(db).create_or_get_idempotent(
            webhook_id=webhook_id,
            event_type="test.created",
            payload={"value": 1},
            idempotency_key=idem_key,
            event_id=uuid.uuid4(),
        )
        db.commit()
        return delivery.id, delivery.event_id, created
    finally:
        db.close()


def test_concurrent_idempotency_key_creates_one_delivery():
    _, webhook_ids = _create_integration_with_webhooks()
    webhook_id = webhook_ids[0]
    key = f"req-{uuid.uuid4()}"

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(_idempotent_insert, webhook_id, key)
        second = executor.submit(_idempotent_insert, webhook_id, key)
        results = [first.result(timeout=15), second.result(timeout=15)]

    assert results[0][:2] == results[1][:2]
    assert sorted(created for _, _, created in results) == [False, True]

    db = SessionLocal()
    try:
        rows = db.execute(
            select(WebhookDelivery).where(
                WebhookDelivery.webhook_id == webhook_id,
                WebhookDelivery.idempotency_key == key,
            )
        ).scalars().all()
        assert len(rows) == 1
    finally:
        db.close()


def test_retry_attempts_retain_the_same_event_id():
    _, webhook_ids = _create_integration_with_webhooks()
    original_id, event_id, _ = _idempotent_insert(webhook_ids[0], f"req-{uuid.uuid4()}")
    db = SessionLocal()
    try:
        original = db.get(WebhookDelivery, original_id)
        retry = WebhookDeliveryRepository(db).create(
            webhook_id=webhook_ids[0],
            event_type=original.event_type,
            payload=original.payload,
            attempt_number=2,
            event_id=original.event_id,
        )
        assert retry.event_id == event_id
    finally:
        db.close()


def test_fanout_uses_one_event_id_for_all_subscribers():
    integration_id, webhook_ids = _create_integration_with_webhooks(count=2)
    db = SessionLocal()
    try:
        integration = db.get(Integration, integration_id)
        rows = WebhookService(db).trigger_event(
            integration=integration,
            event_type="test.created",
            payload={"value": 1},
            idempotency_key=f"fanout-{uuid.uuid4()}",
        )
        assert {row.webhook_id for row in rows} == set(webhook_ids)
        assert len({row.event_id for row in rows}) == 1
        assert len({row.payload_body for row in rows}) == 1
        assert rows[0].payload_body == b'{"value":1}'
        assert {row.payload_format_version for row in rows} == {1}
    finally:
        db.close()


def test_service_rejects_idempotency_key_reuse_with_different_payload():
    integration_id, _ = _create_integration_with_webhooks()
    key = f"req-{uuid.uuid4()}"
    db = SessionLocal()
    try:
        integration = db.get(Integration, integration_id)
        service = WebhookService(db)
        service.trigger_event(
            integration=integration, event_type="test.created",
            payload={"value": 1}, idempotency_key=key,
        )
        with pytest.raises(ConflictError):
            service.trigger_event(
                integration=integration, event_type="test.created",
                payload={"value": 2}, idempotency_key=key,
            )
    finally:
        db.rollback()
        db.close()
