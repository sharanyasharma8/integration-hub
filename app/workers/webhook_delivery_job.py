"""
The webhook delivery job.

Delivery attempts run in an RQ worker. Each retry is a new delivery row so
that the delivery log retains the full attempt history.
"""

import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.webhook_delivery import DeliveryStatus
from app.repositories.webhook_repository import WebhookDeliveryRepository, WebhookRepository
from app.utils.hmac_signer import serialize_payload, sign_payload
from app.utils.url_safety import validate_public_http_url


def _get_queue():
    from app.workers.worker import get_delivery_queue

    return get_delivery_queue()


def deliver_webhook(delivery_id: str) -> None:
    """Attempt one delivery and schedule a delayed retry when appropriate."""
    db = SessionLocal()
    try:
        delivery_repo = WebhookDeliveryRepository(db)
        webhook_repo = WebhookRepository(db)

        delivery = delivery_repo.get_by_id(uuid.UUID(delivery_id))
        if delivery is None:
            return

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

        try:
            validate_public_http_url(webhook.target_url)
        except ValueError as exc:
            delivery_repo.mark_result(
                delivery,
                status=DeliveryStatus.EXHAUSTED,
                response_status_code=None,
                response_body_snippet=None,
                error_message=f"Webhook destination rejected: {exc}",
                duration_ms=None,
                delivered_at=None,
                next_retry_at=None,
            )
            return

        body = serialize_payload(delivery.payload)
        signature = sign_payload(delivery.payload, webhook.signing_secret)
        headers = {
            "Content-Type": "application/json",
            "X-IntegrationHub-Signature": signature,
            "X-IntegrationHub-Event": delivery.event_type,
            "X-IntegrationHub-Delivery-Id": str(delivery.id),
        }

        start = time.monotonic()
        try:
            with httpx.Client(
                timeout=settings.WEBHOOK_DELIVERY_TIMEOUT_SECONDS,
                follow_redirects=False,
                trust_env=False,
            ) as client:
                response = client.post(webhook.target_url, content=body, headers=headers)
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
    """Persist the failed attempt and enqueue the next attempt with backoff."""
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
    _get_queue().enqueue_in(
        timedelta(seconds=backoff_seconds),
        deliver_webhook,
        str(new_delivery.id),
    )
