"""Authenticated upload and owner-scoped fleet analytics routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.deps import get_current_integration, get_current_user
from app.core.rate_limit import rate_limit
from app.models.integration import Integration
from app.models.user import User
from app.schemas.device_telemetry import (
    DeviceTelemetryIngestResponse,
    DeviceTelemetryReportRequest,
    FleetSummaryResponse,
)
from app.services.device_telemetry_service import DeviceTelemetryService

router = APIRouter(tags=["Device telemetry"])


@router.post(
    "/device-telemetry/reports",
    response_model=DeviceTelemetryIngestResponse,
    dependencies=[
        Depends(
            rate_limit(
                "device-telemetry:ingest",
                settings.RATE_LIMIT_EVENT_PER_WINDOW,
            )
        )
    ],
)
def ingest_device_report(
    payload: DeviceTelemetryReportRequest,
    integration: Integration = Depends(get_current_integration),
    db: Session = Depends(get_db),
) -> DeviceTelemetryIngestResponse:
    record, reused = DeviceTelemetryService(db).ingest(
        integration=integration,
        payload=payload,
    )
    return DeviceTelemetryIngestResponse(
        id=record.id,
        report_id=record.report_id,
        device_id=record.device_id,
        collected_at=record.collected_at,
        reused=reused,
    )


@router.get(
    "/integrations/{integration_id}/device-telemetry/fleet-summary",
    response_model=FleetSummaryResponse,
)
def get_fleet_summary(
    integration_id: uuid.UUID,
    window_days: int = Query(default=30, ge=1, le=180),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FleetSummaryResponse:
    summary = DeviceTelemetryService(db).fleet_summary(
        integration_id=integration_id,
        owner_id=current_user.id,
        window_days=window_days,
    )
    return FleetSummaryResponse.model_validate(summary)
