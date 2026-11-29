"""Offline tests for webhook signing, delivery and retry history."""

import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.models.webhook_delivery import DeliveryStatus
from app.services import webhook_service
from app.utils.hmac_signer import sign_payload, verify_signature
from app.workers import webhook_delivery_job


def make_webhook():
    return SimpleNamespace(
        id=uuid.uuid4(),
        integration_id=uuid.uuid4(),
        target_url="https://receiver.invalid/webhooks",
        signing_secret="test-only-webhook-secret",
        is_active=True,
    )


def make_delivery(webhook, *, attempt_number=1):
    return SimpleNamespace(
        id=uuid.uuid4(),
        webhook_id=webhook.id,
        event_type="invoice.paid",
        payload={"invoice_id": "inv_123", "amount": 2500},
        status=DeliveryStatus.PENDING,
        attempt_number=attempt_number,
        response_status_code=None,
        response_body_snippet=None,
        error_message=None,
        duration_ms=None,
        delivered_at=None,
        next_retry_at=None,
    )


class FakeDatabase:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakeDeliveryRepository:
    def __init__(self, initial_delivery):
        self.rows = [initial_delivery]
        self.marked = []

    def get_by_id(self, delivery_id):
        return next(
            (row for row in self.rows if str(row.id) == str(delivery_id)),
            None,
        )

    def mark_result(self, delivery, **values):
        for name, value in values.items():
            setattr(delivery, name, value)
        self.marked.append(delivery)
        return delivery

    def create(self, *, webhook_id, event_type, payload, attempt_number=1):
        delivery = SimpleNamespace(
            id=uuid.uuid4(),
            webhook_id=webhook_id,
            event_type=event_type,
            payload=payload,
            status=DeliveryStatus.PENDING,
            attempt_number=attempt_number,
            response_status_code=None,
            response_body_snippet=None,
            error_message=None,
            duration_ms=None,
            delivered_at=None,
            next_retry_at=None,
        )
        self.rows.append(delivery)
        return delivery


class FakeWebhookRepository:
    def __init__(self, webhook):
        self.webhook = webhook

    def get_by_id(self, webhook_id):
        return self.webhook if webhook_id == self.webhook.id else None


class FakeQueue:
    def __init__(self):
        self.immediate = []
        self.delayed = []

    def enqueue(self, function, *args):
        self.immediate.append((function, args))

    def enqueue_in(self, delay, function, *args):
        self.delayed.append((delay, function, args))


def install_delivery_fakes(monkeypatch, webhook, delivery):
    db = FakeDatabase()
    delivery_repository = FakeDeliveryRepository(delivery)
    webhook_repository = FakeWebhookRepository(webhook)
    queue = FakeQueue()

    monkeypatch.setattr(webhook_delivery_job, "SessionLocal", lambda: db)
    monkeypatch.setattr(
        webhook_delivery_job,
        "WebhookDeliveryRepository",
        lambda _db: delivery_repository,
    )
    monkeypatch.setattr(
        webhook_delivery_job,
        "WebhookRepository",
        lambda _db: webhook_repository,
    )
    monkeypatch.setattr(webhook_delivery_job, "_get_queue", lambda: queue)

    return db, delivery_repository, queue


def test_hmac_signature_rejects_modified_payload_and_signature():
    payload = {"event": "invoice.paid", "data": {"invoice_id": "inv_123"}}
    secret = "receiver-shared-secret"
    signature = sign_payload(payload, secret)

    assert verify_signature(payload, secret, signature)
    assert not verify_signature(
        {"event": "invoice.paid", "data": {"invoice_id": "inv_tampered"}},
        secret,
        signature,
    )
    modified_signature = ("0" if signature[0] != "0" else "1") + signature[1:]
    assert not verify_signature(payload, secret, modified_signature)


def test_successful_delivery_records_response_and_signed_request(monkeypatch):
    webhook = make_webhook()
    delivery = make_delivery(webhook)
    db, delivery_repository, queue = install_delivery_fakes(
        monkeypatch, webhook, delivery
    )
    sent = {}

    def fake_post(url, *, json, headers, timeout):
        sent.update(url=url, json=json, headers=headers, timeout=timeout)
        return SimpleNamespace(status_code=204, text="accepted")

    monkeypatch.setattr(webhook_delivery_job.httpx, "post", fake_post)

    webhook_delivery_job.deliver_webhook(str(delivery.id))

    assert delivery.status is DeliveryStatus.SUCCESS
    assert delivery.response_status_code == 204
    assert delivery.response_body_snippet == "accepted"
    assert delivery.delivered_at is not None
    assert delivery.next_retry_at is None
    assert len(delivery_repository.rows) == 1
    assert sent["url"] == webhook.target_url
    assert sent["headers"]["X-IntegrationHub-Event"] == delivery.event_type
    assert sent["headers"]["X-IntegrationHub-Delivery-Id"] == str(delivery.id)
    assert verify_signature(
        sent["json"],
        webhook.signing_secret,
        sent["headers"]["X-IntegrationHub-Signature"],
    )
    assert queue.delayed == []
    assert db.closed


def run_failed_delivery(monkeypatch, *, attempt_number=1, max_attempts=5):
    webhook = make_webhook()
    delivery = make_delivery(webhook, attempt_number=attempt_number)
    db, delivery_repository, queue = install_delivery_fakes(
        monkeypatch, webhook, delivery
    )
    monkeypatch.setattr(
        webhook_delivery_job.settings,
        "WEBHOOK_MAX_RETRY_ATTEMPTS",
        max_attempts,
    )
    monkeypatch.setattr(
        webhook_delivery_job.settings,
        "WEBHOOK_RETRY_BASE_DELAY_SECONDS",
        4,
    )
    monkeypatch.setattr(
        webhook_delivery_job.httpx,
        "post",
        lambda *_args, **_kwargs: SimpleNamespace(
            status_code=503, text="receiver unavailable"
        ),
    )

    webhook_delivery_job.deliver_webhook(str(delivery.id))

    return db, delivery_repository, queue, delivery


def test_failed_delivery_schedules_exponential_backoff_retry(monkeypatch):
    _db, delivery_repository, queue, original = run_failed_delivery(monkeypatch)

    assert original.status is DeliveryStatus.FAILED
    assert original.response_status_code == 503
    assert "Non-2xx response: 503" in original.error_message
    assert original.next_retry_at is not None
    assert len(delivery_repository.rows) == 2
    assert len(queue.delayed) == 1

    delay, function, args = queue.delayed[0]
    assert delay == timedelta(seconds=4)
    assert function is webhook_delivery_job.deliver_webhook
    assert args == (str(delivery_repository.rows[1].id),)


def test_automatic_retry_is_a_separate_traceable_attempt(monkeypatch):
    _db, delivery_repository, queue, original = run_failed_delivery(monkeypatch)

    retry = delivery_repository.rows[1]
    assert retry.id != original.id
    assert retry.webhook_id == original.webhook_id
    assert retry.event_type == original.event_type
    assert retry.payload == original.payload
    assert retry.attempt_number == original.attempt_number + 1
    assert retry.status is DeliveryStatus.PENDING

    # The first attempt remains a failed historical row; retry creation
    # does not turn that row back into pending or replace its identifier.
    assert original.status is DeliveryStatus.FAILED
    assert original.attempt_number == 1
    assert delivery_repository.rows[0] is original
    assert queue.delayed[0][2] == (str(retry.id),)


def test_retry_limit_exhausts_delivery_without_enqueuing_another_attempt(monkeypatch):
    _db, delivery_repository, queue, original = run_failed_delivery(
        monkeypatch,
        attempt_number=3,
        max_attempts=3,
    )

    assert original.status is DeliveryStatus.EXHAUSTED
    assert original.next_retry_at is None
    assert len(delivery_repository.rows) == 1
    assert queue.delayed == []


def test_event_trigger_persists_pending_rows_and_enqueues_async_jobs(monkeypatch):
    integration = SimpleNamespace(id=uuid.uuid4())
    matching_webhook = make_webhook()
    matching_webhook.integration_id = integration.id
    queued_webhook = make_webhook()
    queued_webhook.integration_id = integration.id
    lookup = {}

    class FakeWebhookRepositoryForTrigger:
        def __init__(self, _db):
            pass

        def list_active_for_event(self, integration_id, event_type):
            lookup["integration_id"] = integration_id
            lookup["event_type"] = event_type
            return [matching_webhook, queued_webhook]

    class FakeDeliveryRepositoryForTrigger:
        def __init__(self, _db):
            self.created = []

        def create(self, *, webhook_id, event_type, payload):
            row = SimpleNamespace(
                id=uuid.uuid4(),
                webhook_id=webhook_id,
                event_type=event_type,
                payload=payload,
                status=DeliveryStatus.PENDING,
            )
            self.created.append(row)
            return row

    delivery_repository = FakeDeliveryRepositoryForTrigger(None)
    queue = FakeQueue()
    monkeypatch.setattr(
        webhook_service,
        "WebhookRepository",
        FakeWebhookRepositoryForTrigger,
    )
    monkeypatch.setattr(
        webhook_service,
        "WebhookDeliveryRepository",
        lambda _db: delivery_repository,
    )
    monkeypatch.setattr(
        "app.workers.worker.get_delivery_queue",
        lambda: queue,
    )

    service = webhook_service.WebhookService(db=object())
    payload = {"invoice_id": "inv_async"}
    deliveries = service.trigger_event(
        integration=integration,
        event_type="invoice.paid",
        payload=payload,
    )

    assert lookup == {
        "integration_id": integration.id,
        "event_type": "invoice.paid",
    }
    assert len(deliveries) == 2
    assert all(row.status is DeliveryStatus.PENDING for row in deliveries)
    assert len(queue.immediate) == 2
    assert all(
        function is webhook_delivery_job.deliver_webhook
        for function, _args in queue.immediate
    )
    assert {
        args[0] for _function, args in queue.immediate
    } == {str(row.id) for row in deliveries}
    assert all(row.payload == payload for row in deliveries)
