"""Pinned, encrypted-secret webhook delivery with durable retry intents."""
import http.client
import logging
import random
import ssl
import time
import uuid
from datetime import datetime, timedelta, timezone

from cryptography.fernet import InvalidToken

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.webhook_delivery import DeliveryStatus
from app.repositories.webhook_repository import WebhookDeliveryRepository, WebhookRepository
from app.utils.hmac_signer import SUPPORTED_PAYLOAD_FORMAT_VERSIONS, sign_body
from app.utils.pinned_http import pinned_post
from app.utils.url_safety import DNSResolutionError, resolve_public_http_url
from app.utils.webhook_secrets import decrypt_signing_secret

logger = logging.getLogger("integrationhub.delivery")


def is_retryable_status(status_code: int) -> bool:
    return status_code in {408, 425, 429} or 500 <= status_code <= 599


def retry_delay_seconds(attempt_number: int) -> int:
    """Exponential delay with bounded jitter."""
    ceiling = min(
        settings.WEBHOOK_RETRY_MAX_DELAY_SECONDS,
        settings.WEBHOOK_RETRY_BASE_DELAY_SECONDS * (2 ** max(0, attempt_number - 1)),
    )
    return min(
        settings.WEBHOOK_RETRY_MAX_DELAY_SECONDS,
        max(1, int(random.uniform(0.5, 1.5) * ceiling)),
    )


def deliver_webhook(delivery_id: str) -> None:
    """Claim one attempt, send persisted bytes and record the result under its lease."""
    db = SessionLocal()
    started = time.monotonic()
    delivery_repo = WebhookDeliveryRepository(db)
    try:
        parsed_id = uuid.UUID(delivery_id)
        lease_token = delivery_repo.claim_for_processing(
            parsed_id, lease_seconds=settings.WEBHOOK_PROCESSING_LEASE_SECONDS
        )
        if lease_token is None:
            return
        delivery = delivery_repo.get_by_id(parsed_id)
        if delivery is None:
            return

        if delivery.payload_format_version not in SUPPORTED_PAYLOAD_FORMAT_VERSIONS:
            delivery_repo.mark_result(
                delivery, lease_token=lease_token,
                status=DeliveryStatus.EXHAUSTED, response_status_code=None,
                response_body_snippet=None,
                error_message="Unsupported webhook payload format version.",
                duration_ms=None, delivered_at=None, next_retry_at=None,
            )
            logger.error("Webhook delivery rejected an unsupported payload format")
            return
        if not isinstance(delivery.payload_body, bytes):
            delivery_repo.mark_result(
                delivery, lease_token=lease_token,
                status=DeliveryStatus.EXHAUSTED, response_status_code=None,
                response_body_snippet=None,
                error_message="Persisted webhook request body is invalid.",
                duration_ms=None, delivered_at=None, next_retry_at=None,
            )
            logger.error("Webhook delivery rejected an invalid persisted request body")
            return

        webhook = WebhookRepository(db).get_by_id(delivery.webhook_id)
        if webhook is None or not webhook.is_active:
            delivery_repo.mark_result(
                delivery, lease_token=lease_token,
                status=DeliveryStatus.FAILED, response_status_code=None,
                response_body_snippet=None, error_message="Webhook is inactive.",
                duration_ms=None, delivered_at=None, next_retry_at=None,
            )
            logger.warning("Webhook delivery skipped because destination is inactive")
            return

        try:
            addresses = resolve_public_http_url(
                webhook.target_url, require_https=settings.is_production
            )
        except DNSResolutionError:
            duration_ms = int((time.monotonic() - started) * 1000)
            _record_failure(
                db, delivery_repo, delivery, lease_token=lease_token,
                response_status_code=None, response_body_snippet=None,
                error_message="Webhook DNS resolution failed.",
                duration_ms=duration_ms, retryable=True,
            )
            return
        except ValueError:
            delivery_repo.mark_result(
                delivery, lease_token=lease_token,
                status=DeliveryStatus.EXHAUSTED, response_status_code=None,
                response_body_snippet=None,
                error_message="Webhook destination rejected by security policy.",
                duration_ms=None, delivered_at=None, next_retry_at=None,
            )
            logger.warning("Webhook delivery rejected by destination security policy")
            return

        try:
            signing_secret = decrypt_signing_secret(
                webhook.signing_secret, webhook_id=str(webhook.id)
            )
        except (RuntimeError, InvalidToken, ssl.SSLError):
            delivery_repo.mark_result(
                delivery, lease_token=lease_token,
                status=DeliveryStatus.EXHAUSTED, response_status_code=None,
                response_body_snippet=None,
                error_message="Webhook signing secret could not be decrypted.",
                duration_ms=None, delivered_at=None, next_retry_at=None,
            )
            logger.error("Webhook signing secret decryption failed")
            return

        body = delivery.payload_body
        headers = {
            "Content-Type": "application/json",
            "X-IntegrationHub-Signature": sign_body(body, signing_secret),
            "X-IntegrationHub-Event": delivery.event_type,
            "X-IntegrationHub-Delivery-Id": str(delivery.id),
            "X-IntegrationHub-Event-ID": str(delivery.event_id),
        }
        try:
            response_status, response_body = pinned_post(
                webhook.target_url, addresses=addresses, body=body, headers=headers,
                timeout=settings.WEBHOOK_DELIVERY_TIMEOUT_SECONDS,
                max_response_bytes=settings.WEBHOOK_RESPONSE_BODY_MAX_BYTES,
            )
        except (OSError, TimeoutError, ssl.SSLError, http.client.HTTPException) as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            _record_failure(
                db, delivery_repo, delivery, lease_token=lease_token,
                response_status_code=None, response_body_snippet=None,
                error_message=f"Network delivery failed ({type(exc).__name__}).",
                duration_ms=duration_ms, retryable=True,
            )
            return

        duration_ms = int((time.monotonic() - started) * 1000)
        if 200 <= response_status < 300:
            updated = delivery_repo.mark_result(
                delivery, lease_token=lease_token,
                status=DeliveryStatus.SUCCESS, response_status_code=response_status,
                response_body_snippet=response_body[:settings.WEBHOOK_RESPONSE_BODY_MAX_BYTES],
                error_message=None, duration_ms=duration_ms,
                delivered_at=datetime.now(timezone.utc), next_retry_at=None,
            )
            if not updated:
                logger.info(
                    "Ignoring stale webhook success result",
                    extra={"extra_fields": {"delivery_id": delivery_id}},
                )
                return
            logger.info("Webhook delivered", extra={"extra_fields": {
                "delivery_id": str(delivery.id), "event_id": str(delivery.event_id),
                "status_code": response_status, "duration_ms": duration_ms,
            }})
            return

        _record_failure(
            db, delivery_repo, delivery, lease_token=lease_token,
            response_status_code=response_status,
            response_body_snippet=response_body[:settings.WEBHOOK_RESPONSE_BODY_MAX_BYTES],
            error_message=f"Webhook receiver returned HTTP {response_status}.",
            duration_ms=duration_ms, retryable=is_retryable_status(response_status),
        )
    except Exception:
        logger.exception(
            "Webhook delivery job failed",
            extra={"extra_fields": {"delivery_id": delivery_id}},
        )
        raise
    finally:
        db.close()


def _record_failure(
    db, delivery_repo, delivery, *,
    lease_token: uuid.UUID, response_status_code: int | None,
    response_body_snippet: str | None, error_message: str,
    duration_ms: int, retryable: bool,
) -> None:
    """Commit a failed attempt and next intent only while this worker owns its lease."""
    exhausted = not retryable or delivery.attempt_number >= settings.WEBHOOK_MAX_RETRY_ATTEMPTS
    if exhausted:
        updated = delivery_repo.mark_result(
            delivery, lease_token=lease_token,
            status=DeliveryStatus.EXHAUSTED if retryable else DeliveryStatus.FAILED,
            response_status_code=response_status_code,
            response_body_snippet=response_body_snippet,
            error_message=error_message, duration_ms=duration_ms,
            delivered_at=None, next_retry_at=None,
        )
        if not updated:
            logger.info(
                "Ignoring stale webhook failure result",
                extra={"extra_fields": {"delivery_id": str(delivery.id)}},
            )
        return

    delay = retry_delay_seconds(delivery.attempt_number)
    next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
    updated = delivery_repo.mark_result(
        delivery, lease_token=lease_token,
        status=DeliveryStatus.FAILED, response_status_code=response_status_code,
        response_body_snippet=response_body_snippet, error_message=error_message,
        duration_ms=duration_ms, delivered_at=None, next_retry_at=next_retry_at,
        commit=False,
    )
    if not updated:
        logger.info(
            "Ignoring stale webhook retry result",
            extra={"extra_fields": {"delivery_id": str(delivery.id)}},
        )
        return
    delivery_repo.create(
        webhook_id=delivery.webhook_id, event_type=delivery.event_type,
        payload=delivery.payload, payload_body=delivery.payload_body,
        payload_format_version=delivery.payload_format_version,
        attempt_number=delivery.attempt_number + 1,
        event_id=delivery.event_id, next_retry_at=next_retry_at, commit=False,
    )
    db.commit()
    logger.info("Webhook retry scheduled", extra={"extra_fields": {
        "event_id": str(delivery.event_id), "attempt_number": delivery.attempt_number + 1,
        "retry_delay_seconds": delay, "status_code": response_status_code,
    }})
