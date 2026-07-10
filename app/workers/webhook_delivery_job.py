"""
The webhook delivery job.

This function runs inside an RQ worker process (see worker.py), never
inside the FastAPI request/response cycle — that separation is the
entire point of having a queue: a slow or dead customer endpoint must
never block or slow down our own API.

Retry strategy: exponential backoff, capped at
settings.WEBHOOK_MAX_RETRY_ATTEMPTS. Each retry is a *new* delivery
row (same webhook_id, incremented attempt_number) rather than
mutating the original row in place — this preserves a complete,
append-only audit trail of every attempt, which is what the delivery
logs endpoint actually displays.
"""

import time
from datetime import datetime, timedelta, timezone

import httpx

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.webhook_delivery import DeliveryStatus
from app.repositories.webhook_repository import WebhookDeliveryRepository, WebhookRepository
from app.utils.hmac_signer import sign_payload


def _get_queue():
    # Imported lazily to avoid a circular import at module load time
    # between this module and worker.py.
    from app.workers.worker import get_delivery_queue

    return get_delivery_queue()


def deliver_webhook(delivery_id: str) -> None:
    """
    Attempt to deliver the given WebhookDelivery row. On failure,
    schedules a follow-up retry (a new delivery row + a new enqueued
    job) with exponential backoff, up to the configured attempt limit.

    `delivery_id` is passed as a string (not uuid.UUID) because RQ
    serializes job arguments, and str is the safest cross-process type.
    """
    import uuid

    db = SessionLocal()
    try:
        delivery_repo = WebhookDeliveryRepository(db)
        webhook_repo = WebhookRepository(db)

        delivery = delivery_repo.get_by_id(uuid.UUID(delivery_id))
        if delivery is None:
            return  # Delivery row was deleted (e.g. webhook removed); nothing to do.

        webhook = webhook_repo.get_by_id(delivery.webhook_id)
        if webhook is None or not webhook.is_active:
            delivery_repo.mark_result(
                delivery,
                status=DeliveryStatus.FAILED,
                response_status_code=None,
                response_body_snippet=None,
                error_message="Webhook was deleted or deactivated before delivery.",
                duration_ms=None,
                delivered_at=None,
                next_retry_at=None,
            )
            return

        signature = sign_payload(delivery.payload, webhook.signing_secret)
        headers = {
            "Content-Type": "application/json",
            "X-IntegrationHub-Signature": signature,
            "X-IntegrationHub-Event": delivery.event_type,
            "X-IntegrationHub-Delivery-Id": str(delivery.id),
        }

        start = time.monotonic()
        try:
            response = httpx.post(
                webhook.target_url,
                json=delivery.payload,
                headers=headers,
                timeout=settings.WEBHOOK_DELIVERY_TIMEOUT_SECONDS,
            )
            duration_ms = int((time.monotonic() - start) * 1000)

            if 200 <= response.status_code < 300:
                delivery_repo.mark_result(
                    delivery,
                    status=DeliveryStatus.SUCCESS,
                    response_status_code=response.status_code,
                    response_body_snippet=response.text[:500],
                    error_message=None,
                    duration_ms=duration_ms,
                    delivered_at=datetime.now(timezone.utc),
                    next_retry_at=None,
                )
                return

            _handle_failure(
                delivery_repo,
                delivery,
                response_status_code=response.status_code,
                response_body_snippet=response.text[:500],
                error_message=f"Non-2xx response: {response.status_code}",
                duration_ms=duration_ms,
            )

        except httpx.RequestError as exc:
            duration_ms = int((time.monotonic() - start) * 1000)
            _handle_failure(
                delivery_repo,
                delivery,
                response_status_code=None,
                response_body_snippet=None,
                error_message=f"Request failed: {exc.__class__.__name__}: {exc}",
                duration_ms=duration_ms,
            )
    finally:
        db.close()


def _handle_failure(
    delivery_repo: WebhookDeliveryRepository,
    delivery,
    *,
    response_status_code: int | None,
    response_body_snippet: str | None,
    error_message: str,
    duration_ms: int,
) -> None:
    """
    Marks the current attempt as failed. If attempts remain, schedules
    a new delivery row + a delayed retry job with exponential backoff:
    delay = base_delay * 2^(attempt_number - 1).
    """
    if delivery.attempt_number >= settings.WEBHOOK_MAX_RETRY_ATTEMPTS:
        delivery_repo.mark_result(
            delivery,
            status=DeliveryStatus.EXHAUSTED,
            response_status_code=response_status_code,
            response_body_snippet=response_body_snippet,
            error_message=error_message,
            duration_ms=duration_ms,
            delivered_at=None,
            next_retry_at=None,
        )
        return

    backoff_seconds = settings.WEBHOOK_RETRY_BASE_DELAY_SECONDS * (
        2 ** (delivery.attempt_number - 1)
    )
    next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=backoff_seconds)

    delivery_repo.mark_result(
        delivery,
        status=DeliveryStatus.FAILED,
        response_status_code=response_status_code,
        response_body_snippet=response_body_snippet,
        error_message=error_message,
        duration_ms=duration_ms,
        delivered_at=None,
        next_retry_at=next_retry_at,
    )

    new_delivery = delivery_repo.create(
        webhook_id=delivery.webhook_id,
        event_type=delivery.event_type,
        payload=delivery.payload,
        attempt_number=delivery.attempt_number + 1,
    )

    queue = _get_queue()
    queue.enqueue_in(
        timedelta(seconds=backoff_seconds),
        deliver_webhook,
        str(new_delivery.id),
    )
