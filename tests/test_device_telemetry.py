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
    driver_errors: int = 0,
    design: int = 50000,
    full: int = 45000,
    driver_version: str = "1.2.3",
):
    return SimpleNamespace(
        device_id=device_id,
        collected_at=collected_at or datetime.now(timezone.utc),
        manufacturer="Example OEM",
        model=model,
        os_name="Windows 11",
        os_version="10.0",
        os_build=build,
        architecture="64-bit",
        reliability={
            "sample_window_hours": 168,
            "crash_count": crashes,
            "app_hang_count": 0,
            "driver_error_count": driver_errors,
            "unexpected_shutdown_count": 0,
            "whea_error_count": 0,
        },
        power={
            "design_capacity_mwh": design,
            "full_charge_capacity_mwh": full,
            "discharge_rate_mw": 1200,
        },
        drivers=[
            {
                "name": "Example Driver",
                "provider": "Example",
                "version": driver_version,
            }
        ],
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
    assert len(summary["compatibility_matrix"]) == 2
    versions = {item["version"]: item["devices"] for item in summary["driver_versions"]}
    assert versions == {"2.0.0": 1, "1.2.3": 1}


def test_fleet_summary_handles_missing_battery_capacity() -> None:
    report = make_report(uuid.uuid4(), design=0, full=0)
    summary = aggregate_fleet_reports([report], window_days=7)
    assert summary["cohorts"][0]["average_battery_health_percent"] is None


def test_reports_require_timezone_and_reject_unknown_fields() -> None:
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


def test_identifies_an_elevated_oem_model_and_windows_build_cohort() -> None:
    now = datetime.now(timezone.utc)
    reports = [
        make_report(uuid.uuid4(), model="Model A", build="26100", crashes=6, collected_at=now)
        for _ in range(3)
    ]
    reports.extend(
        make_report(uuid.uuid4(), model="Model B", build="26200", crashes=0, collected_at=now)
        for _ in range(3)
    )

    summary = aggregate_fleet_reports(reports, window_days=30)
    findings = [
        finding for finding in summary["findings"]
        if finding["scope"] == "hardware_os_cohort" and finding["metric"] == "crash_count"
    ]
    assert len(findings) == 1
    assert findings[0]["target"]["model"] == "Model A"
    assert findings[0]["target"]["os_build"] == "26100"
    assert findings[0]["target_devices"] == 3
    assert findings[0]["comparison_devices"] == 3
    assert findings[0]["classification"] == "investigation_candidate"


def test_identifies_one_device_outlier_against_same_hardware_peers() -> None:
    now = datetime.now(timezone.utc)
    reports = [
        make_report(uuid.uuid4(), crashes=0, collected_at=now)
        for _ in range(4)
    ]
    outlier_id = uuid.uuid4()
    reports.append(make_report(outlier_id, crashes=5, collected_at=now))

    summary = aggregate_fleet_reports(reports, window_days=30)
    findings = [
        finding for finding in summary["findings"]
        if finding["scope"] == "single_device" and finding["metric"] == "crash_count"
    ]
    assert len(findings) == 1
    assert findings[0]["target"]["device_id"] == str(outlier_id)
    assert findings[0]["comparison_devices"] == 4


def test_cohort_findings_are_suppressed_without_minimum_support() -> None:
    now = datetime.now(timezone.utc)
    reports = [
        make_report(uuid.uuid4(), model="Model A", build="26100", crashes=20, collected_at=now),
        make_report(uuid.uuid4(), model="Model B", build="26200", crashes=0, collected_at=now),
    ]
    summary = aggregate_fleet_reports(reports, window_days=30)
    assert summary["findings"] == []



def test_driver_version_comparison_only_compares_versions_of_same_driver() -> None:
    now = datetime.now(timezone.utc)
    reports = [
        make_report(
            uuid.uuid4(),
            model="Same Model",
            build="26100",
            crashes=0,
            driver_errors=6,
            driver_version="1.0.0",
            collected_at=now,
        )
        for _ in range(3)
    ]
    reports.extend(
        make_report(
            uuid.uuid4(),
            model="Same Model",
            build="26100",
            crashes=0,
            driver_errors=0,
            driver_version="2.0.0",
            collected_at=now,
        )
        for _ in range(3)
    )

    summary = aggregate_fleet_reports(reports, window_days=30)
    findings = [
        item for item in summary["findings"]
        if item["scope"] == "driver_version_association"
    ]

    assert len(findings) == 1
    assert findings[0]["target"]["driver_name"] == "Example Driver"
    assert findings[0]["target"]["driver_version"] == "1.0.0"
    assert findings[0]["comparison_scope"] == "other_versions_of_same_driver_in_same_hardware_build_cohort"
    assert "do not identify the responsible driver per event" in findings[0]["note"]



def test_identifies_windows_build_issue_across_different_models() -> None:
    now = datetime.now(timezone.utc)
    affected = [
        make_report(
            uuid.uuid4(),
            model=f"Target Model {index}",
            build="26100",
            crashes=6,
            collected_at=now,
        )
        for index in range(3)
    ]
    comparison = [
        make_report(
            uuid.uuid4(),
            model=f"Control Model {index}",
            build="26200",
            crashes=0,
            collected_at=now,
        )
        for index in range(3)
    ]

    summary = aggregate_fleet_reports(affected + comparison, window_days=30)
    findings = [
        item for item in summary["findings"]
        if item["scope"] == "os_build_cohort" and item["metric"] == "crash_count"
    ]

    assert len(findings) == 1
    assert findings[0]["target"] == {"os_build": "26100"}
    assert findings[0]["target_devices"] == 3
    assert findings[0]["comparison_devices"] == 3


def test_surfaces_same_metric_across_multiple_hardware_cohorts() -> None:
    now = datetime.now(timezone.utc)
    reports = []
    for model in ("Model A", "Model B", "Model C"):
        reports.extend(
            make_report(
                uuid.uuid4(),
                model=model,
                build="26100",
                crashes=1,
                collected_at=now,
            )
            for _ in range(4)
        )

    summary = aggregate_fleet_reports(reports, window_days=30)
    findings = [
        item for item in summary["findings"]
        if item["scope"] == "multi_cohort_signal" and item["metric"] == "crash_count"
    ]

    assert len(findings) == 1
    assert findings[0]["target_devices"] == 12
    assert findings[0]["target"]["cohorts"] == "3"
    assert findings[0]["comparison_devices"] == 0
    assert "no external OEM or Microsoft population baseline" in findings[0]["note"]
