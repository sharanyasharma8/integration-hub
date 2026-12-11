"""PostgreSQL recovery for catalog ingestion runs with expired execution leases."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.catalog_ingestion import CatalogIngestionRecord, CatalogIngestionRun

SUCCESSFUL_OUTCOMES = frozenset({"created", "updated", "unchanged"})
SKIPPED_OUTCOMES = frozenset({"stale", "skipped"})
RECOVERY_CODE = "abandoned_run_recovered"
RECOVERY_MESSAGE = (
    "The catalog ingestion execution lease expired before the run reached a durable terminal state. "
    "No automatic partner retry was issued."
)


def recover_abandoned_catalog_runs(
    db: Session,
    *,
    limit: int = 100,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    """Finalize expired runs with a concurrent-safe PostgreSQL row lock.

    Concurrent invocations use FOR UPDATE SKIP LOCKED, so each run can be
    claimed by at most one recovery process. The run transition, audit
    reconciliation and lease clearing share one transaction. This operation
    never contacts a partner and never creates a completion/outbox event.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
        raise ValueError("limit must be an integer between 1 and 1000")

    now = db.execute(select(func.now())).scalar_one()
    statement = (
        select(CatalogIngestionRun)
        .where(
            CatalogIngestionRun.status == "processing",
            CatalogIngestionRun.lease_token.is_not(None),
            CatalogIngestionRun.lease_expires_at.is_not(None),
            CatalogIngestionRun.lease_expires_at <= now,
        )
        .order_by(CatalogIngestionRun.lease_expires_at, CatalogIngestionRun.started_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    runs = db.execute(statement).scalars().all()

    results: list[dict[str, Any]] = []
    for run in runs:
        info = run.error_info or {}
        partner_type = str(info.get("partner_type") or "unknown")
        records = db.execute(
            select(CatalogIngestionRecord)
            .where(CatalogIngestionRecord.run_id == run.id)
            .order_by(CatalogIngestionRecord.record_index)
            .with_for_update()
        ).scalars().all()

        expired_at = run.lease_expires_at
        results.append(
            {
                "run_id": str(run.id),
                "integration_id": str(run.integration_id),
                "partner_type": partner_type,
                "started_at": run.started_at.isoformat() if run.started_at else None,
                "lease_expired_at": expired_at.isoformat() if expired_at else None,
                "received_record_count": max(run.received_record_count, len(records)),
                "recovered": not dry_run,
                "status": "failed",
                "classification": RECOVERY_CODE,
            }
        )
        if dry_run:
            continue

        recovered_at = now
        by_index = {record.record_index: record for record in records}
        highest_index = max(by_index, default=-1)
        received_count = max(
            run.received_record_count,
            len(records),
            highest_index + 1,
        )

        for record in records:
            if record.processing_started_at is None:
                record.processing_started_at = run.started_at
            if record.processing_completed_at is None:
                record.outcome_status = "failed"
                errors = list(record.validation_errors or [])
                if not any(error.get("code") == RECOVERY_CODE for error in errors):
                    errors.append(
                        {
                            "code": RECOVERY_CODE,
                            "message": (
                                "The source record did not reach a durable terminal outcome "
                                "before the ingestion run lease expired."
                            ),
                        }
                    )
                record.validation_errors = errors
                record.processing_completed_at = recovered_at

        # Durable run counts without corresponding audit rows must remain
        # visible. Do not invent a source product identifier or source payload.
        for record_index in range(received_count):
            if record_index in by_index:
                continue
            placeholder = CatalogIngestionRecord(
                run_id=run.id,
                record_index=record_index,
                external_product_id=None,
                raw_record={
                    "recovery": {
                        "classification": "abandoned_run_record_unavailable"
                    }
                },
                outcome_status="failed",
                validation_errors=[
                    {
                        "code": RECOVERY_CODE,
                        "message": (
                            "The source record and its audit row were unavailable when the "
                            "abandoned ingestion run was recovered; no retry was issued."
                        ),
                    }
                ],
                processing_started_at=run.started_at,
                processing_completed_at=recovered_at,
            )
            db.add(placeholder)
            records.append(placeholder)

        run.received_record_count = max(received_count, len(records))
        run.successful_record_count = sum(
            record.outcome_status in SUCCESSFUL_OUTCOMES for record in records
        )
        run.rejected_record_count = sum(
            record.outcome_status == "rejected" for record in records
        )
        run.skipped_record_count = sum(
            record.outcome_status in SKIPPED_OUTCOMES for record in records
        )
        run.failed_record_count = sum(
            record.outcome_status == "failed" for record in records
        )
        run.status = "failed"
        run.completed_at = recovered_at
        run.lease_token = None
        run.lease_expires_at = None

        retry_count = info.get("retry_count", 0)
        try:
            retry_count = max(0, int(retry_count))
        except (TypeError, ValueError, OverflowError):
            retry_count = 0
        run.error_info = {
            **info,
            "retry_count": retry_count,
            "error": {
                "code": RECOVERY_CODE,
                "message": RECOVERY_MESSAGE,
            },
            "recovery": {
                "classification": "lease_expired",
                "recovered_at": recovered_at.isoformat(),
                "lease_expired_at": expired_at.isoformat() if expired_at else None,
                "original_started_at": (
                    run.started_at.isoformat() if run.started_at else None
                ),
                "partner_retry_issued": False,
            },
        }
        db.add(run)

    if dry_run:
        db.rollback()
        return results

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    return results


def recover_abandoned_catalog_runs_with_session(
    *,
    limit: int = 100,
    dry_run: bool = False,
    session_factory=SessionLocal,
) -> list[dict[str, Any]]:
    """Convenience wrapper for a CLI or externally scheduled operator."""
    db = session_factory()
    try:
        return recover_abandoned_catalog_runs(db, limit=limit, dry_run=dry_run)
    finally:
        db.close()
