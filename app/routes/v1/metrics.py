"""Authenticated Prometheus metrics backed by bounded-cardinality database series."""

import hmac

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import Integer, cast, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.metrics import QUEUE_DEPTH
from app.models.catalog import CatalogCategory
from app.models.catalog_connection import CatalogConnection
from app.models.catalog_ingestion import CatalogIngestionRecord, CatalogIngestionRun
from app.models.webhook_delivery import WebhookDelivery
from app.workers.worker import get_delivery_queue

router = APIRouter(tags=["Operations"])


def _metric_line(name: str, labels: dict[str, str], value: int | float) -> str:
    label_text = ",".join(
        f'{key}="{str(label).replace(chr(92), chr(92) * 2).replace(chr(34), chr(92) + chr(34))}"'
        for key, label in sorted(labels.items())
    )
    suffix = f"{{{label_text}}}" if label_text else ""
    return f"{name}{suffix} {value}\n"


@router.get("/metrics", include_in_schema=False)
def metrics(
    token: str | None = Header(default=None, alias="X-Metrics-Token"),
    db: Session = Depends(get_db),
) -> Response:
    if settings.is_production and (
        token is None or not hmac.compare_digest(token, settings.METRICS_TOKEN)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Metrics authentication required.",
        )

    queue_depth = get_delivery_queue().count
    QUEUE_DEPTH.set(queue_depth)
    lines = [generate_latest().decode("utf-8")]

    delivery_status_counts = db.execute(
        select(WebhookDelivery.status, func.count()).group_by(WebhookDelivery.status)
    ).all()
    lines.extend(
        _metric_line(
            "integrationhub_webhook_deliveries_by_status",
            {"status": getattr(delivery_status, "value", str(delivery_status))},
            int(count),
        )
        for delivery_status, count in delivery_status_counts
    )

    retry_count = db.execute(
        select(func.count())
        .select_from(WebhookDelivery)
        .where(WebhookDelivery.attempt_number > 1)
    ).scalar_one()
    avg_duration = db.execute(
        select(func.avg(WebhookDelivery.duration_ms)).where(
            WebhookDelivery.duration_ms.is_not(None)
        )
    ).scalar_one()
    lines.append(
        _metric_line("integrationhub_webhook_retry_attempts_total", {}, int(retry_count))
    )
    if avg_duration is not None:
        lines.append(
            _metric_line(
                "integrationhub_webhook_delivery_duration_average_milliseconds",
                {},
                round(float(avg_duration), 3),
            )
        )

    run_partner_type = func.coalesce(
        CatalogIngestionRun.error_info["partner_type"].astext,
        "unknown",
    )
    run_counts = db.execute(
        select(
            run_partner_type,
            CatalogIngestionRun.status,
            func.count(),
        )
        .group_by(run_partner_type, CatalogIngestionRun.status)
    ).all()
    lines.append("# HELP integrationhub_catalog_ingestion_runs_total Catalog ingestion runs by partner and status.\n")
    lines.append("# TYPE integrationhub_catalog_ingestion_runs_total gauge\n")
    lines.extend(
        _metric_line(
            "integrationhub_catalog_ingestion_runs_total",
            {"partner_type": partner_type, "status": run_status},
            int(count),
        )
        for partner_type, run_status, count in run_counts
    )

    abandoned_recovered_count = db.execute(
        select(func.count())
        .select_from(CatalogIngestionRun)
        .where(
            CatalogIngestionRun.status == "failed",
            CatalogIngestionRun.error_info["error"]["code"].astext
            == "abandoned_run_recovered",
        )
    ).scalar_one()
    lines.append(
        "# HELP integrationhub_catalog_abandoned_runs_recovered_total "
        "Catalog ingestion runs terminalized after their execution lease expired.\\n"
    )
    lines.append("# TYPE integrationhub_catalog_abandoned_runs_recovered_total gauge\\n")
    lines.append(
        _metric_line(
            "integrationhub_catalog_abandoned_runs_recovered_total",
            {},
            int(abandoned_recovered_count or 0),
        )
    )

    record_counts = db.execute(
        select(
            run_partner_type,
            CatalogIngestionRecord.outcome_status,
            func.count(),
        )
        .join(
            CatalogIngestionRun,
            CatalogIngestionRun.id == CatalogIngestionRecord.run_id,
        )
        .group_by(run_partner_type, CatalogIngestionRecord.outcome_status)
    ).all()
    lines.append("# HELP integrationhub_catalog_ingestion_records_total Catalog source record outcomes.\n")
    lines.append("# TYPE integrationhub_catalog_ingestion_records_total gauge\n")
    lines.extend(
        _metric_line(
            "integrationhub_catalog_ingestion_records_total",
            {"partner_type": partner_type, "outcome": outcome},
            int(count),
        )
        for partner_type, outcome, count in record_counts
    )

    retry_value = cast(CatalogIngestionRun.error_info["retry_count"].astext, Integer)
    retry_partner_type = func.coalesce(
        CatalogIngestionRun.error_info["partner_type"].astext,
        "unknown",
    )
    retry_counts = db.execute(
        select(retry_partner_type, func.coalesce(func.sum(retry_value), 0))
        .group_by(retry_partner_type)
    ).all()
    lines.append("# HELP integrationhub_catalog_sync_retries_total Persisted retry attempts per partner.\n")
    lines.append("# TYPE integrationhub_catalog_sync_retries_total gauge\n")
    lines.extend(
        _metric_line(
            "integrationhub_catalog_sync_retries_total",
            {"partner_type": partner_type},
            int(count),
        )
        for partner_type, count in retry_counts
    )

    rejected_counts = db.execute(
        select(run_partner_type, func.count())
        .select_from(CatalogIngestionRecord)
        .join(
            CatalogIngestionRun,
            CatalogIngestionRun.id == CatalogIngestionRecord.run_id,
        )
        .where(CatalogIngestionRecord.outcome_status == "rejected")
        .group_by(run_partner_type)
    ).all()
    lines.append("# HELP integrationhub_catalog_rejected_records_total Rejected catalog records per partner.\n")
    lines.append("# TYPE integrationhub_catalog_rejected_records_total gauge\n")
    lines.extend(
        _metric_line(
            "integrationhub_catalog_rejected_records_total",
            {"partner_type": partner_type},
            int(count),
        )
        for partner_type, count in rejected_counts
    )

    unmapped_counts = db.execute(
        select(CatalogConnection.partner_type, func.count())
        .select_from(CatalogCategory)
        .join(
            CatalogConnection,
            CatalogConnection.integration_id == CatalogCategory.integration_id,
        )
        .where(CatalogCategory.is_mapped.is_(False))
        .group_by(CatalogConnection.partner_type)
    ).all()
    lines.append("# HELP integrationhub_catalog_unmapped_categories_total Unmapped partner categories.\n")
    lines.append("# TYPE integrationhub_catalog_unmapped_categories_total gauge\n")
    lines.extend(
        _metric_line(
            "integrationhub_catalog_unmapped_categories_total",
            {"partner_type": partner_type},
            int(count),
        )
        for partner_type, count in unmapped_counts
    )

    abandoned_recovered_count = db.execute(
        select(func.count())
        .select_from(CatalogIngestionRun)
        .where(
            CatalogIngestionRun.status == "failed",
            CatalogIngestionRun.error_info["error"]["code"].astext
            == "abandoned_run_recovered",
        )
    ).scalar_one()
    lines.append(
        "# HELP integrationhub_catalog_abandoned_runs_recovered_total "
        "Catalog ingestion runs terminalized after their execution lease expired.\\n"
    )
    lines.append("# TYPE integrationhub_catalog_abandoned_runs_recovered_total gauge\\n")
    lines.append(
        _metric_line(
            "integrationhub_catalog_abandoned_runs_recovered_total",
            {},
            int(abandoned_recovered_count or 0),
        )
    )

    return Response("".join(lines), media_type=CONTENT_TYPE_LATEST)
