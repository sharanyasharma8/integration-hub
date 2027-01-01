"""Ingestion and cohort analysis for Windows device telemetry."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.exceptions.custom_exceptions import IntegrationNotFoundError
from app.models.device_telemetry import DeviceTelemetryReport
from app.models.integration import Integration
from app.repositories.integration_repository import IntegrationRepository
from app.schemas.device_telemetry import DeviceTelemetryReportRequest


def _report_hash(payload: DeviceTelemetryReportRequest) -> str:
    encoded = json.dumps(
        payload.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _record_values(payload: DeviceTelemetryReportRequest) -> dict[str, Any]:
    device = payload.device.model_dump()
    return {
        "schema_version": payload.schema_version,
        "collected_at": payload.collected_at,
        "manufacturer": device["manufacturer"],
        "model": device["model"],
        "os_name": device["os_name"],
        "os_version": device["os_version"],
        "os_build": device["os_build"],
        "architecture": device["architecture"],
        "drivers": [item.model_dump() for item in payload.drivers],
        "reliability": payload.reliability.model_dump(),
        "power": payload.power.model_dump(),
        "etw": payload.etw.model_dump(),
    }


def aggregate_fleet_reports(
    reports: list[Any],
    *,
    window_days: int,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    """Aggregate recent snapshots, using only the latest report per device."""
    latest_by_device: dict[str, Any] = {}
    reports_by_device = Counter(str(report.device_id) for report in reports)
    for report in sorted(reports, key=lambda item: item.collected_at, reverse=True):
        latest_by_device.setdefault(str(report.device_id), report)

    cohorts: dict[tuple[str, str, str], dict[str, Any]] = {}
    driver_devices: dict[tuple[str, str, str], set[str]] = defaultdict(set)

    for device_id, report in latest_by_device.items():
        key = (report.manufacturer or "Unknown", report.model or "Unknown", report.os_build or "Unknown")
        cohort = cohorts.setdefault(
            key,
            {
                "manufacturer": key[0],
                "model": key[1],
                "os_build": key[2],
                "devices": 0,
                "reports": 0,
                "crash_count": 0,
                "app_hang_count": 0,
                "unexpected_shutdown_count": 0,
                "driver_error_count": 0,
                "whea_error_count": 0,
                "driver_etw_event_count": 0,
                "power_etw_event_count": 0,
                "reliability_etw_event_count": 0,
                "sample_hours_total": 0,
                "battery_health_values": [],
                "discharge_rate_values": [],
            },
        )
        cohort["devices"] += 1
        cohort["reports"] += reports_by_device[device_id]
        reliability = report.reliability or {}
        cohort["sample_hours_total"] += int(reliability.get("sample_window_hours") or 0)
        for field in (
            "crash_count",
            "app_hang_count",
            "unexpected_shutdown_count",
            "driver_error_count",
            "whea_error_count",
        ):
            cohort[field] += int(reliability.get(field) or 0)

        etw_categories = (report.etw or {}).get("category_counts") or {}
        cohort["driver_etw_event_count"] += int(etw_categories.get("driver") or 0)
        cohort["power_etw_event_count"] += int(etw_categories.get("power") or 0)
        cohort["reliability_etw_event_count"] += int(etw_categories.get("reliability") or 0)

        power = report.power or {}
        design = power.get("design_capacity_mwh")
        full = power.get("full_charge_capacity_mwh")
        discharge_rate = power.get("discharge_rate_mw")
        if isinstance(design, (int, float)) and design > 0 and isinstance(full, (int, float)):
            cohort["battery_health_values"].append(round(max(0.0, min(100.0, full / design * 100)), 2))
        if isinstance(discharge_rate, (int, float)) and discharge_rate >= 0:
            cohort["discharge_rate_values"].append(float(discharge_rate))

        for driver in report.drivers or []:
            name = str(driver.get("name") or "Unknown")[:200]
            provider = str(driver.get("provider") or "Unknown")[:160]
            version = str(driver.get("version") or "Unknown")[:80]
            driver_devices[(name, provider, version)].add(device_id)

    rendered_cohorts = []
    for cohort in cohorts.values():
        health = cohort.pop("battery_health_values")
        discharge_rates = cohort.pop("discharge_rate_values")
        sample_days = cohort.pop("sample_hours_total") / 24
        cohort["sample_device_days"] = round(sample_days, 2)
        cohort["crash_rate_per_device_day"] = (
            round(cohort["crash_count"] / sample_days, 4) if sample_days else None
        )
        cohort["app_hang_rate_per_device_day"] = (
            round(cohort["app_hang_count"] / sample_days, 4) if sample_days else None
        )
        cohort["driver_error_rate_per_device_day"] = (
            round(cohort["driver_error_count"] / sample_days, 4) if sample_days else None
        )
        cohort["average_battery_health_percent"] = (
            round(sum(health) / len(health), 2) if health else None
        )
        cohort["average_discharge_rate_mw"] = (
            round(sum(discharge_rates) / len(discharge_rates), 2) if discharge_rates else None
        )
        rendered_cohorts.append(cohort)
    rendered_cohorts.sort(key=lambda item: (-item["devices"], item["manufacturer"], item["model"]))

    rendered_drivers = [
        {
            "name": name,
            "provider": provider,
            "version": version,
            "devices": len(device_ids),
        }
        for (name, provider, version), device_ids in driver_devices.items()
    ]
    rendered_drivers.sort(key=lambda item: (-item["devices"], item["name"], item["version"]))

    return {
        "window_days": window_days,
        "devices_reporting": len(latest_by_device),
        "reports_received": len(reports),
        "cohorts": rendered_cohorts,
        "driver_versions": rendered_drivers[:100],
        "generated_at": generated_at or datetime.now(timezone.utc),
    }


class DeviceTelemetryService:
    def __init__(self, db: Session):
        self.db = db

    def ingest(
        self,
        *,
        integration: Integration,
        payload: DeviceTelemetryReportRequest,
    ) -> tuple[DeviceTelemetryReport, bool]:
        if not integration.is_enabled:
            raise HTTPException(status_code=403, detail="Integration is disabled.")

        encoded_size = len(
            json.dumps(payload.model_dump(mode="json"), separators=(",", ":")).encode("utf-8")
        )
        if encoded_size > 262_144:
            raise HTTPException(status_code=413, detail="Telemetry report exceeds 256 KiB.")

        digest = _report_hash(payload)
        identity = (
            DeviceTelemetryReport.integration_id == integration.id,
            DeviceTelemetryReport.device_id == payload.device_id,
            DeviceTelemetryReport.report_id == payload.report_id,
        )
        existing = self.db.execute(
            select(DeviceTelemetryReport).where(*identity)
        ).scalar_one_or_none()
        if existing is not None:
            if existing.payload_sha256 != digest:
                raise HTTPException(
                    status_code=409,
                    detail="This report identity was already used with different contents.",
                )
            return existing, True

        record = DeviceTelemetryReport(
            integration_id=integration.id,
            device_id=payload.device_id,
            report_id=payload.report_id,
            payload_sha256=digest,
            **_record_values(payload),
        )
        self.db.add(record)
        try:
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            existing = self.db.execute(
                select(DeviceTelemetryReport).where(*identity)
            ).scalar_one_or_none()
            if existing is not None and existing.payload_sha256 == digest:
                return existing, True
            raise HTTPException(
                status_code=409,
                detail="A conflicting report with this identity already exists.",
            ) from None
        self.db.refresh(record)
        return record, False

    def fleet_summary(
        self,
        *,
        integration_id: uuid.UUID,
        owner_id: uuid.UUID,
        window_days: int,
    ) -> dict[str, Any]:
        integration = IntegrationRepository(self.db).get_by_id_for_owner(
            integration_id, owner_id
        )
        if integration is None:
            raise IntegrationNotFoundError(f"Integration '{integration_id}' not found.")
        if not integration.is_enabled:
            raise HTTPException(status_code=403, detail="Integration is disabled.")

        cutoff = datetime.now(timezone.utc) - timedelta(days=window_days)
        reports = self.db.execute(
            select(DeviceTelemetryReport)
            .where(
                DeviceTelemetryReport.integration_id == integration_id,
                DeviceTelemetryReport.collected_at >= cutoff,
            )
            .order_by(DeviceTelemetryReport.collected_at.desc())
            .limit(10_000)
        ).scalars().all()
        return aggregate_fleet_reports(list(reports), window_days=window_days)
