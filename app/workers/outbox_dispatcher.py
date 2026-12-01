"""Recoverable PostgreSQL-to-RQ outbox dispatcher."""
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select, update

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.metrics import QUEUE_DEPTH
from app.models.webhook_delivery import DeliveryStatus, WebhookDelivery

logger = logging.getLogger("integrationhub.outbox")


def dispatch_pending_deliveries_once(batch_size: int = 100) -> int:
    """Enqueue due pending rows; lease recovery makes publish failures recoverable."""
    from app.workers.webhook_delivery_job import deliver_webhook
    from app.workers.worker import get_delivery_queue

    now = datetime.now(timezone.utc)
    stale_before = now - timedelta(seconds=settings.WEBHOOK_PROCESSING_LEASE_SECONDS)
    db = SessionLocal()
    try:
        db.execute(
            update(WebhookDelivery)
            .where(
                WebhookDelivery.status == DeliveryStatus.PENDING,
                WebhookDelivery.queue_enqueued_at.is_not(None),
                WebhookDelivery.queue_enqueued_at < stale_before,
                or_(
                    WebhookDelivery.processing_started_at.is_(None),
                    WebhookDelivery.processing_started_at < stale_before,
                ),
            )
            .values(processing_started_at=None, queue_enqueued_at=None)
        )
        rows = db.execute(
            select(WebhookDelivery)
            .where(
                WebhookDelivery.status == DeliveryStatus.PENDING,
                WebhookDelivery.processing_started_at.is_(None),
                WebhookDelivery.queue_enqueued_at.is_(None),
                or_(WebhookDelivery.next_retry_at.is_(None), WebhookDelivery.next_retry_at <= now),
            )
            .order_by(WebhookDelivery.created_at)
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        ).scalars().all()

        queue = get_delivery_queue()
        for delivery in rows:
            queue.enqueue(
                deliver_webhook,
                str(delivery.id),
                job_id=f"delivery-{delivery.id}-{uuid.uuid4().hex[:12]}",
                result_ttl=86400,
                failure_ttl=604800,
            )
            delivery.queue_enqueued_at = now
        db.commit()
        QUEUE_DEPTH.set(queue.count)
        return len(rows)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def run_outbox_dispatcher(stop_event: threading.Event, interval_seconds: float = 1.0) -> None:
    while not stop_event.is_set():
        try:
            count = dispatch_pending_deliveries_once()
            if count:
                logger.info("outbox rows dispatched", extra={"extra_fields": {"count": count}})
        except Exception:
            logger.exception("outbox dispatch cycle failed")
        stop_event.wait(interval_seconds)
