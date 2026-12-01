"""Token-protected Prometheus metrics with shared DB/Redis delivery measurements."""
import hmac

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.metrics import QUEUE_DEPTH
from app.models.webhook_delivery import WebhookDelivery
from app.workers.worker import get_delivery_queue

router = APIRouter(tags=["Operations"])


@router.get("/metrics", include_in_schema=False)
def metrics(
    token: str | None = Header(default=None, alias="X-Metrics-Token"),
    db: Session = Depends(get_db),
) -> Response:
    if settings.is_production and (
        token is None or not hmac.compare_digest(token, settings.METRICS_TOKEN)
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Metrics authentication required.")

    queue_depth = get_delivery_queue().count
    QUEUE_DEPTH.set(queue_depth)
    lines = [generate_latest().decode("utf-8")]

    status_counts = db.execute(
        select(WebhookDelivery.status, func.count()).group_by(WebhookDelivery.status)
    ).all()
    for delivery_status, count in status_counts:
        label = getattr(delivery_status, "value", str(delivery_status))
        lines.append(
            f'integrationhub_webhook_deliveries_by_status{{status="{label}"}} {int(count)}\\n'
        )

    retry_count = db.execute(
        select(func.count()).select_from(WebhookDelivery).where(WebhookDelivery.attempt_number > 1)
    ).scalar_one()
    avg_duration = db.execute(
        select(func.avg(WebhookDelivery.duration_ms)).where(WebhookDelivery.duration_ms.is_not(None))
    ).scalar_one()
    lines.append(f"integrationhub_webhook_retry_attempts_total {int(retry_count)}\\n")
    if avg_duration is not None:
        lines.append(
            f"integrationhub_webhook_delivery_duration_average_milliseconds {float(avg_duration):.3f}\\n"
        )
    return Response("".join(lines), media_type=CONTENT_TYPE_LATEST)
