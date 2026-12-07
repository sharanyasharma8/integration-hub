"""PostgreSQL integration coverage for immutable webhook request bytes."""
import json
import uuid

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError

from app.core.database import SessionLocal
from app.models.integration import Integration
from app.models.user import User
from app.models.webhook import Webhook
from app.models.webhook_delivery import DeliveryStatus, WebhookDelivery
from app.repositories.webhook_repository import WebhookDeliveryRepository
from app.services.webhook_service import WebhookService
from app.utils.hmac_signer import (
    LEGACY_DB_PAYLOAD_FORMAT_VERSION,
    PAYLOAD_FORMAT_VERSION,
    serialize_payload,
    sign_body,
)
from app.workers.webhook_delivery_job import deliver_webhook


def _seed_delivery(
    payload: dict, *, legacy_insert: bool = False, idempotency_key: str | None = None
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    db = SessionLocal()
    try:
        user = User(
            email=f"{uuid.uuid4()}@example.test",
            hashed_password="test-hash",
            full_name="Payload body test",
        )
        db.add(user)
        db.flush()
        integration = Integration(owner_id=user.id, name="payload bytes test")
        db.add(integration)
        db.flush()
        webhook = Webhook(
            integration_id=integration.id,
            target_url="https://receiver.example.test/webhooks",
            event_type="payload.test",
            signing_secret="payload-body-test-secret",
        )
        db.add(webhook)
        db.flush()

        if legacy_insert:
            delivery_id = uuid.uuid4()
            db.execute(
                text(
                    """
                    INSERT INTO webhook_deliveries
                        (id, event_id, webhook_id, event_type, payload, idempotency_key)
                    VALUES
                        (:id, :event_id, :webhook_id, :event_type, CAST(:payload AS JSONB), :idempotency_key)
                    """
                ),
                {
                    "id": delivery_id,
                    "event_id": uuid.uuid4(),
                    "webhook_id": webhook.id,
                    "event_type": webhook.event_type,
                    "payload": json.dumps(payload),
                    "idempotency_key": idempotency_key,
                },
            )
        else:
            delivery = WebhookDeliveryRepository(db).create(
                webhook_id=webhook.id,
                event_type=webhook.event_type,
                payload=payload,
            )
            delivery_id = delivery.id

        ids = user.id, integration.id, webhook.id, delivery_id
        db.commit()
        return ids
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _delete_seed(user_id: uuid.UUID, integration_id: uuid.UUID, webhook_id: uuid.UUID) -> None:
    db = SessionLocal()
    try:
        db.execute(delete(WebhookDelivery).where(WebhookDelivery.webhook_id == webhook_id))
        webhook = db.get(Webhook, webhook_id)
        integration = db.get(Integration, integration_id)
        user = db.get(User, user_id)
        if webhook is not None:
            db.delete(webhook)
        if integration is not None:
            db.delete(integration)
        if user is not None:
            db.delete(user)
        db.commit()
    finally:
        db.close()



def test_idempotent_replay_accepts_legacy_payload_format():
    payload = {"event": "subscription.updated", "region": "東京"}
    idempotency_key = "legacy-format-replay"
    user_id, integration_id, webhook_id, delivery_id = _seed_delivery(
        payload,
        legacy_insert=True,
        idempotency_key=idempotency_key,
    )
    try:
        db = SessionLocal()
        try:
            integration = db.get(Integration, integration_id)
            assert integration is not None
            replayed = WebhookService(db).trigger_event(
                integration=integration,
                event_type="payload.test",
                payload=payload,
                idempotency_key=idempotency_key,
            )
            assert len(replayed) == 1
            assert replayed[0].id == delivery_id
            assert replayed[0].payload_format_version == LEGACY_DB_PAYLOAD_FORMAT_VERSION
        finally:
            db.close()
    finally:
        _delete_seed(user_id, integration_id, webhook_id)

def test_repository_persists_canonical_body_and_retry_preserves_it():
    payload = {
        "invoice": {"id": "in_123", "region": "東京"},
        "amount": 1099,
        "paid": True,
    }
    user_id, integration_id, webhook_id, delivery_id = _seed_delivery(payload)
    try:
        db = SessionLocal()
        try:
            original = db.get(WebhookDelivery, delivery_id)
            assert original is not None
            assert original.payload_body == serialize_payload(payload)
            assert original.payload_format_version == PAYLOAD_FORMAT_VERSION

            db.execute(
                update(WebhookDelivery)
                .where(WebhookDelivery.id == delivery_id)
                .values(status=DeliveryStatus.FAILED)
            )
            db.commit()

            retry = WebhookService(db).retry_delivery(
                integration_id=integration_id,
                owner_id=user_id,
                webhook_id=webhook_id,
                delivery_id=delivery_id,
            )
            assert retry.payload_body == original.payload_body
            assert retry.payload_format_version == original.payload_format_version
            assert retry.event_id == original.event_id
            assert retry.id != original.id
        finally:
            db.close()
    finally:
        _delete_seed(user_id, integration_id, webhook_id)


@pytest.mark.parametrize(
    ("legacy_insert", "expected_version"),
    [
        (False, PAYLOAD_FORMAT_VERSION),
        (True, LEGACY_DB_PAYLOAD_FORMAT_VERSION),
    ],
)
def test_python_worker_signs_and_sends_identical_persisted_bytes(
    monkeypatch, legacy_insert: bool, expected_version: int
):
    payload = {"event": "payment.succeeded", "amount": 501, "region": "東京"}
    user_id, integration_id, webhook_id, delivery_id = _seed_delivery(
        payload, legacy_insert=legacy_insert
    )
    captured = {}
    try:
        monkeypatch.setattr(
            "app.workers.webhook_delivery_job.resolve_public_http_url",
            lambda _url, require_https: ["93.184.216.34"],
        )

        def fake_post(url, *, addresses, body, headers, timeout, max_response_bytes):
            captured.update(
                url=url,
                addresses=addresses,
                body=body,
                headers=headers,
                timeout=timeout,
                max_response_bytes=max_response_bytes,
            )
            return 204, "accepted"

        monkeypatch.setattr("app.workers.webhook_delivery_job.pinned_post", fake_post)

        db = SessionLocal()
        try:
            before = db.execute(
                select(WebhookDelivery).where(WebhookDelivery.id == delivery_id)
            ).scalar_one()
            assert before.payload_format_version == expected_version
            if legacy_insert:
                legacy_expected = db.execute(
                    text(
                        """
                        SELECT convert_to(payload::text, 'UTF8')
                        FROM webhook_deliveries WHERE id = :delivery_id
                        """
                    ),
                    {"delivery_id": delivery_id},
                ).scalar_one()
                assert before.payload_body == bytes(legacy_expected)
        finally:
            db.close()

        deliver_webhook(str(delivery_id))

        db = SessionLocal()
        try:
            stored = db.execute(
                select(WebhookDelivery).where(WebhookDelivery.id == delivery_id)
            ).scalar_one()
            assert stored.status is DeliveryStatus.SUCCESS
            assert captured["body"] == stored.payload_body
            assert captured["headers"]["X-IntegrationHub-Signature"] == sign_body(
                stored.payload_body, "payload-body-test-secret"
            )
            assert captured["headers"]["Content-Type"] == "application/json"
        finally:
            db.close()
    finally:
        _delete_seed(user_id, integration_id, webhook_id)



def test_persisted_payload_and_wire_bytes_are_immutable():
    payload = {"event": "immutable.test", "amount": 42}
    user_id, integration_id, webhook_id, delivery_id = _seed_delivery(payload)
    try:
        db = SessionLocal()
        try:
            mutations = [
                {"payload": {"event": "tampered"}},
                {"payload_body": b'{"event":"tampered"}'},
                {"payload_format_version": 2},
            ]
            for values in mutations:
                with pytest.raises(DBAPIError, match="webhook delivery payload is immutable"):
                    db.execute(
                        update(WebhookDelivery)
                        .where(WebhookDelivery.id == delivery_id)
                        .values(**values)
                    )
                db.rollback()

            stored = db.get(WebhookDelivery, delivery_id)
            assert stored is not None
            assert stored.payload == payload
            assert stored.payload_body == serialize_payload(payload)
            assert stored.payload_format_version == PAYLOAD_FORMAT_VERSION

            # Delivery state transitions must remain writable.
            db.execute(
                update(WebhookDelivery)
                .where(WebhookDelivery.id == delivery_id)
                .values(error_message="retry diagnostic")
            )
            db.commit()
        finally:
            db.close()
    finally:
        _delete_seed(user_id, integration_id, webhook_id)
