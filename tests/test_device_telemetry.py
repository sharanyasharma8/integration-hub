"""Contract tests for Windows device telemetry schemas and aggregation."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.schemas.device_telemetry import DeviceTelemetryReportRequest
from app.services.device_telemetry_service import aggregate_fleet_reports


def make_report(
    device_id: uuid.UUID,
    *,
    model: str = "Model A",
    build: str = "26100",
    collected_at: datetime | None = None,
    crashes: int = 1,
    design: int = 50000,
    full: int = 45000,
    driver_version: str = "1.2.3",
):
    return SimpleNamespace(
        device_id=device_id,
        collected_at=collected_at or datetime.now(timezone.utc),
        manufacturer="Example OEM",
        model=model,
        os_build=build,
        reliability={"sample_window_hours": 168, "crash_count": crashes, "app_hang_count": 0},
        power={
            "design_capacity_mwh": design,
            "full_charge_capacity_mwh": full,
            "discharge_rate_mw": 1200,
        },
        drivers=[{"name": "Example Driver", "provider": "Example", "version": driver_version}],
        etw={"category_counts": {"driver": 2, "power": 1, "reliability": 3}},
    )


def test_fleet_summary_uses_latest_report_per_device() -> None:
    device_a = uuid.uuid4()
    device_b = uuid.uuid4()
    now = datetime.now(timezone.utc)
    reports = [
        make_report(device_a, collected_at=now - timedelta(days=2), crashes=8),
        make_report(device_a, collected_at=now, crashes=2, driver_version="2.0.0"),
        make_report(device_b, model="Model B", collected_at=now, crashes=3, full=40000),
    ]

    summary = aggregate_fleet_reports(reports, window_days=30)
    assert summary["reports_received"] == 3
    assert summary["devices_reporting"] == 2
    by_model = {item["model"]: item for item in summary["cohorts"]}
    assert by_model["Model A"]["crash_count"] == 2
    assert by_model["Model A"]["reports"] == 2
    assert by_model["Model A"]["sample_device_days"] == 7.0
    assert by_model["Model A"]["crash_rate_per_device_day"] == 0.2857
    assert by_model["Model A"]["average_battery_health_percent"] == 90.0
    assert by_model["Model A"]["average_discharge_rate_mw"] == 1200.0
    assert by_model["Model B"]["crash_count"] == 3
    versions = {item["version"]: item["devices"] for item in summary["driver_versions"]}
    assert versions == {"2.0.0": 1, "1.2.3": 1}


def test_fleet_summary_handles_missing_battery_capacity() -> None:
    report = make_report(uuid.uuid4(), design=0, full=0)
    summary = aggregate_fleet_reports([report], window_days=7)
    assert summary["cohorts"][0]["average_battery_health_percent"] is None


def test_report_schema_requires_timezone_and_rejects_unknown_fields() -> None:
    payload = {
        "schema_version": "1.0",
        "report_id": str(uuid.uuid4()),
        "device_id": str(uuid.uuid4()),
        "collected_at": "2026-12-31T12:00:00",
        "device": {"manufacturer": "Example", "model": "Laptop"},
        "reliability": {"sample_window_hours": 168},
    }
    with pytest.raises(ValidationError):
        DeviceTelemetryReportRequest.model_validate(payload)

    payload["collected_at"] = "2026-12-31T12:00:00Z"
    payload["raw_etl_payload"] = "not accepted"
    with pytest.raises(ValidationError):
        DeviceTelemetryReportRequest.model_validate(payload)


def test_report_schema_bounds_driver_inventory() -> None:
    payload = {
        "schema_version": "1.0",
        "report_id": str(uuid.uuid4()),
        "device_id": str(uuid.uuid4()),
        "collected_at": "2026-12-31T12:00:00Z",
        "device": {"manufacturer": "Example", "model": "Laptop"},
        "reliability": {"sample_window_hours": 168},
        "drivers": [{"name": "driver"}] * 201,
    }
    with pytest.raises(ValidationError):
        DeviceTelemetryReportRequest.model_validate(payload)
