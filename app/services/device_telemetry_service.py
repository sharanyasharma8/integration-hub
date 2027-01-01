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


_METRICS = (
    "crash_count",
    "app_hang_count",
    "driver_error_count",
    "unexpected_shutdown_count",
    "whea_error_count",
)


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


def _safe_number(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) and value >= 0 else 0.0


def _rate(count: float, sample_hours: float) -> float | None:
    sample_days = sample_hours / 24
    return round(count / sample_days, 4) if sample_days > 0 else None


def _cohort_key(report: Any) -> tuple[str, str, str]:
    return (
        report.manufacturer or "Unknown",
        report.model or "Unknown",
        report.os_build or "Unknown",
    )


def _new_metric_totals() -> dict[str, float]:
    return {metric: 0.0 for metric in _METRICS}


def _finding(
    *,
    scope: str,
    metric: str,
    target: dict[str, str],
    target_devices: int,
    target_events: float,
    target_hours: float,
    comparison_scope: str,
    comparison_devices: int,
    comparison_events: float,
    comparison_hours: float,
) -> dict[str, Any]:
    return {
        "scope": scope,
        "metric": metric,
        "target": target,
        "target_devices": target_devices,
        "target_events": int(target_events),
        "target_sample_device_days": round(target_hours / 24, 2),
        "target_rate_per_device_day": _rate(target_events, target_hours),
        "comparison_scope": comparison_scope,
        "comparison_devices": comparison_devices,
        "comparison_events": int(comparison_events),
        "comparison_sample_device_days": round(comparison_hours / 24, 2),
        "comparison_rate_per_device_day": _rate(comparison_events, comparison_hours),
        "classification": "investigation_candidate",
        "note": (
            "This is a telemetry association, not proof of root cause. Check event "
            "timing, trace stacks, driver history and repeatability before acting."
        ),
    }


def _build_findings(
    device_rows: dict[str, dict[str, Any]],
    cohort_totals: dict[tuple[str, str, str], dict[str, Any]],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    all_ids = set(device_rows)

    # Compare one device with peers that share the same OEM, model and OS build.
    for device_id, device in device_rows.items():
        peers = [
            peer for peer_id, peer in device_rows.items()
            if peer_id != device_id and peer["cohort_key"] == device["cohort_key"]
        ]
        if len(peers) < 4 or device["sample_hours"] < 24:
            continue
        peer_hours = sum(peer["sample_hours"] for peer in peers)
        if peer_hours < 7 * 24:
            continue
        for metric in _METRICS:
            target_events = device["metrics"][metric]
            peer_events = sum(peer["metrics"][metric] for peer in peers)
            target_rate = _rate(target_events, device["sample_hours"])
            peer_rate = _rate(peer_events, peer_hours)
            if target_events < 2 or target_rate is None or peer_rate is None:
                continue
            if target_rate >= max(peer_rate * 3, peer_rate + 0.05):
                findings.append(
                    _finding(
                        scope="single_device",
                        metric=metric,
                        target={
                            "device_id": device_id,
                            "manufacturer": device["cohort_key"][0],
                            "model": device["cohort_key"][1],
                            "os_build": device["cohort_key"][2],
                        },
                        target_devices=1,
                        target_events=target_events,
                        target_hours=device["sample_hours"],
                        comparison_scope="same_hardware_and_build_peers",
                        comparison_devices=len(peers),
                        comparison_events=peer_events,
                        comparison_hours=peer_hours,
                    )
                )

    # Compare a Windows build across OEMs and models to isolate build-specific signals.
    build_groups: dict[str, set[str]] = defaultdict(set)
    for device_id, device in device_rows.items():
        build_groups[device["cohort_key"][2]].add(device_id)

    for build, target_ids in build_groups.items():
        comparison_ids = all_ids - target_ids
        target_devices = [device_rows[item] for item in target_ids]
        comparison_devices = [device_rows[item] for item in comparison_ids]
        if len(target_devices) < 3 or len(comparison_devices) < 3:
            continue
        target_hours = sum(item["sample_hours"] for item in target_devices)
        comparison_hours = sum(item["sample_hours"] for item in comparison_devices)
        if target_hours < 7 * 24 or comparison_hours < 7 * 24:
            continue
        for metric in _METRICS:
            target_events = sum(item["metrics"][metric] for item in target_devices)
            comparison_events = sum(item["metrics"][metric] for item in comparison_devices)
            target_rate = _rate(target_events, target_hours)
            comparison_rate = _rate(comparison_events, comparison_hours)
            if (
                target_events >= 3
                and target_rate is not None
                and comparison_rate is not None
                and target_rate >= max(comparison_rate * 2, comparison_rate + 0.02)
            ):
                findings.append(
                    _finding(
                        scope="os_build_cohort",
                        metric=metric,
                        target={"os_build": build},
                        target_devices=len(target_devices),
                        target_events=target_events,
                        target_hours=target_hours,
                        comparison_scope="other_windows_builds",
                        comparison_devices=len(comparison_devices),
                        comparison_events=comparison_events,
                        comparison_hours=comparison_hours,
                    )
                )

    # Identify a signal appearing across several distinct hardware/build cohorts.
    # This is coverage within the uploaded sample, not a global incident declaration.
    for metric in _METRICS:
        affected_ids = {
            device_id
            for device_id, device in device_rows.items()
            if device["metrics"][metric] > 0
        }
        affected_cohorts = {
            device_rows[device_id]["cohort_key"] for device_id in affected_ids
        }
        if len(affected_ids) < 10 or len(affected_cohorts) < 3:
            continue
        affected_hours = sum(device_rows[item]["sample_hours"] for item in affected_ids)
        if affected_hours < 14 * 24:
            continue
        event_count = sum(device_rows[item]["metrics"][metric] for item in affected_ids)
        findings.append(
            {
                "scope": "multi_cohort_signal",
                "metric": metric,
                "target": {"cohorts": str(len(affected_cohorts))},
                "target_devices": len(affected_ids),
                "target_events": int(event_count),
                "target_sample_device_days": round(affected_hours / 24, 2),
                "target_rate_per_device_day": _rate(event_count, affected_hours),
                "comparison_scope": "not_applicable_presence_across_cohorts",
                "comparison_devices": 0,
                "comparison_events": 0,
                "comparison_sample_device_days": 0.0,
                "comparison_rate_per_device_day": None,
                "classification": "investigation_candidate",
                "note": (
                    "This metric appears across several hardware/build cohorts in the "
                    "participating devices. It may represent unrelated failures; there is "
                    "no external OEM or Microsoft population baseline in this dataset."
                ),
            }
        )

    # Compare each hardware/build group with the remaining participating devices.
    for key, cohort in cohort_totals.items():
        cohort_ids = cohort["device_ids"]
        other_ids = all_ids - cohort_ids
        other_devices = [device_rows[item] for item in other_ids]
        if len(cohort_ids) < 3 or len(other_devices) < 3:
            continue
        other_hours = sum(item["sample_hours"] for item in other_devices)
        if cohort["sample_hours"] < 7 * 24 or other_hours < 7 * 24:
            continue
        for metric in _METRICS:
            target_events = cohort["metrics"][metric]
            other_events = sum(item["metrics"][metric] for item in other_devices)
            target_rate = _rate(target_events, cohort["sample_hours"])
            other_rate = _rate(other_events, other_hours)
            if target_events < 3 or target_rate is None or other_rate is None:
                continue
            if target_rate >= max(other_rate * 2, other_rate + 0.02):
                findings.append(
                    _finding(
                        scope="hardware_os_cohort",
                        metric=metric,
                        target={
                            "manufacturer": key[0],
                            "model": key[1],
                            "os_build": key[2],
                        },
                        target_devices=len(cohort_ids),
                        target_events=target_events,
                        target_hours=cohort["sample_hours"],
                        comparison_scope="all_other_reporting_cohorts",
                        comparison_devices=len(other_devices),
                        comparison_events=other_events,
                        comparison_hours=other_hours,
                    )
                )

    # Compare versions only within the same driver family. A machine-level
    # driver-error count is not attributed to every installed driver.
    driver_versions: dict[tuple[str, str, str, str, str], dict[str, set[str]]] = defaultdict(
        lambda: defaultdict(set)
    )
    for device_id, device in device_rows.items():
        for driver in device["drivers"]:
            family = (
                str(driver.get("name") or "Unknown")[:200],
                str(driver.get("provider") or "Unknown")[:160],
                *device["cohort_key"],
            )
            version = str(driver.get("version") or "Unknown")[:80]
            driver_versions[family][version].add(device_id)

    for family, versions in driver_versions.items():
        for version, target_ids in versions.items():
            comparison_ids = set().union(
                *(ids for other_version, ids in versions.items() if other_version != version)
            ) if len(versions) > 1 else set()
            target_devices = [device_rows[item] for item in target_ids]
            comparison_devices = [device_rows[item] for item in comparison_ids]
            if len(target_devices) < 3 or len(comparison_devices) < 3:
                continue
            target_hours = sum(item["sample_hours"] for item in target_devices)
            comparison_hours = sum(item["sample_hours"] for item in comparison_devices)
            if target_hours < 7 * 24 or comparison_hours < 7 * 24:
                continue
            target_events = sum(
                item["metrics"]["driver_error_count"] for item in target_devices
            )
            comparison_events = sum(
                item["metrics"]["driver_error_count"] for item in comparison_devices
            )
            target_rate = _rate(target_events, target_hours)
            comparison_rate = _rate(comparison_events, comparison_hours)
            if (
                target_events >= 3
                and target_rate is not None
                and comparison_rate is not None
                and target_rate >= max(comparison_rate * 2, comparison_rate + 0.02)
            ):
                finding = _finding(
                    scope="driver_version_association",
                    metric="driver_error_count",
                    target={
                        "driver_name": family[0],
                        "driver_provider": family[1],
                        "driver_version": version,
                        "manufacturer": family[2],
                        "model": family[3],
                        "os_build": family[4],
                    },
                    target_devices=len(target_devices),
                    target_events=target_events,
                    target_hours=target_hours,
                    comparison_scope="other_versions_of_same_driver_in_same_hardware_build_cohort",
                    comparison_devices=len(comparison_devices),
                    comparison_events=comparison_events,
                    comparison_hours=comparison_hours,
                )
                finding["note"] = (
                    "The signal compares device-level driver-error rates for different "
                    "versions of the same driver family within one OEM/model/Windows-build "
                    "cohort. Current Event Log counters do not identify the responsible "
                    "driver per event; use WPA stacks and driver-specific event attribution "
                    "before assigning cause."
                )
                findings.append(finding)

    findings.sort(
        key=lambda item: (
            item["scope"],
            item["metric"],
            str(item["target"]),
        )
    )
    return findings[:100]


def aggregate_fleet_reports(
    reports: list[Any],
    *,
    window_days: int,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    """Aggregate latest device snapshots and emit sample-bounded comparison signals."""
    latest_by_device: dict[str, Any] = {}
    reports_by_device = Counter(str(report.device_id) for report in reports)
    for report in sorted(reports, key=lambda item: item.collected_at, reverse=True):
        latest_by_device.setdefault(str(report.device_id), report)

    cohorts: dict[tuple[str, str, str], dict[str, Any]] = {}
    driver_devices: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    device_rows: dict[str, dict[str, Any]] = {}

    for device_id, report in latest_by_device.items():
        key = _cohort_key(report)
        cohort = cohorts.setdefault(
            key,
            {
                "manufacturer": key[0],
                "model": key[1],
                "os_build": key[2],
                "os_name": report.os_name or "Unknown",
                "os_version": report.os_version or "Unknown",
                "architecture": report.architecture or "Unknown",
                "devices": 0,
                "reports": 0,
                "metrics": _new_metric_totals(),
                "driver_etw_event_count": 0,
                "power_etw_event_count": 0,
                "reliability_etw_event_count": 0,
                "sample_hours": 0.0,
                "battery_health_values": [],
                "discharge_rate_values": [],
                "driver_versions": set(),
                "device_ids": set(),
            },
        )
        cohort["devices"] += 1
        cohort["reports"] += reports_by_device[device_id]
        cohort["device_ids"].add(device_id)

        reliability = report.reliability or {}
        sample_hours = _safe_number(reliability.get("sample_window_hours"))
        cohort["sample_hours"] += sample_hours
        metrics = {
            metric: _safe_number(reliability.get(metric))
            for metric in _METRICS
        }
        for metric, count in metrics.items():
            cohort["metrics"][metric] += count

        etw_categories = (report.etw or {}).get("category_counts") or {}
        cohort["driver_etw_event_count"] += int(etw_categories.get("driver") or 0)
        cohort["power_etw_event_count"] += int(etw_categories.get("power") or 0)
        cohort["reliability_etw_event_count"] += int(etw_categories.get("reliability") or 0)

        power = report.power or {}
        design = power.get("design_capacity_mwh")
        full = power.get("full_charge_capacity_mwh")
        discharge_rate = power.get("discharge_rate_mw")
        if isinstance(design, (int, float)) and design > 0 and isinstance(full, (int, float)):
            cohort["battery_health_values"].append(
                round(max(0.0, min(100.0, full / design * 100)), 2)
            )
        if isinstance(discharge_rate, (int, float)) and discharge_rate >= 0:
            cohort["discharge_rate_values"].append(float(discharge_rate))

        driver_keys = set()
        for driver in report.drivers or []:
            driver_key = (
                str(driver.get("name") or "Unknown")[:200],
                str(driver.get("provider") or "Unknown")[:160],
                str(driver.get("version") or "Unknown")[:80],
            )
            driver_keys.add(driver_key)
            driver_devices[driver_key].add(device_id)
            cohort["driver_versions"].add(driver_key)

        device_rows[device_id] = {
            "cohort_key": key,
            "sample_hours": sample_hours,
            "metrics": metrics,
            "drivers": [dict(name=name, provider=provider, version=version) for name, provider, version in driver_keys],
        }

    rendered_cohorts = []
    compatibility_matrix = []
    cohort_totals: dict[tuple[str, str, str], dict[str, Any]] = {}
    for key, cohort in cohorts.items():
        health = cohort.pop("battery_health_values")
        discharge_rates = cohort.pop("discharge_rate_values")
        driver_versions = cohort.pop("driver_versions")
        device_ids = cohort.pop("device_ids")
        sample_hours = cohort.pop("sample_hours")
        sample_days = sample_hours / 24
        cohort_totals[key] = {
            "device_ids": device_ids,
            "sample_hours": sample_hours,
            "sample_device_days": sample_days,
            "metrics": cohort["metrics"],
        }
        row = {
            "manufacturer": cohort["manufacturer"],
            "model": cohort["model"],
            "os_build": cohort["os_build"],
            "os_name": cohort["os_name"],
            "os_version": cohort["os_version"],
            "architecture": cohort["architecture"],
            "devices": cohort["devices"],
            "reports": cohort["reports"],
            **{metric: int(cohort["metrics"][metric]) for metric in _METRICS},
            "driver_etw_event_count": cohort["driver_etw_event_count"],
            "power_etw_event_count": cohort["power_etw_event_count"],
            "reliability_etw_event_count": cohort["reliability_etw_event_count"],
            "sample_device_days": round(sample_days, 2),
            "crash_rate_per_device_day": _rate(cohort["metrics"]["crash_count"], sample_hours),
            "app_hang_rate_per_device_day": _rate(cohort["metrics"]["app_hang_count"], sample_hours),
            "driver_error_rate_per_device_day": _rate(
                cohort["metrics"]["driver_error_count"], sample_hours
            ),
            "average_battery_health_percent": (
                round(sum(health) / len(health), 2) if health else None
            ),
            "average_discharge_rate_mw": (
                round(sum(discharge_rates) / len(discharge_rates), 2)
                if discharge_rates else None
            ),
            "driver_version_count": len(driver_versions),
        }
        rendered_cohorts.append(row)
        compatibility_matrix.append(
            {
                "manufacturer": row["manufacturer"],
                "model": row["model"],
                "os_name": row["os_name"],
                "os_version": row["os_version"],
                "os_build": row["os_build"],
                "architecture": row["architecture"],
                "devices": row["devices"],
                "driver_version_count": row["driver_version_count"],
                "crash_rate_per_device_day": row["crash_rate_per_device_day"],
                "driver_error_rate_per_device_day": row["driver_error_rate_per_device_day"],
                "average_battery_health_percent": row["average_battery_health_percent"],
                "average_discharge_rate_mw": row["average_discharge_rate_mw"],
            }
        )
    rendered_cohorts.sort(
        key=lambda item: (-item["devices"], item["manufacturer"], item["model"], item["os_build"])
    )
    compatibility_matrix.sort(
        key=lambda item: (item["manufacturer"], item["model"], item["os_build"])
    )

    rendered_drivers = []
    for (name, provider, version), device_ids in driver_devices.items():
        sample_hours = sum(
            device_rows[device_id]["sample_hours"] for device_id in device_ids
        )
        rendered_drivers.append(
            {
                "name": name,
                "provider": provider,
                "version": version,
                "devices": len(device_ids),
                "sample_device_days": round(sample_hours / 24, 2),
            }
        )
    rendered_drivers.sort(
        key=lambda item: (-item["devices"], item["name"], item["version"])
    )

    return {
        "window_days": window_days,
        "devices_reporting": len(latest_by_device),
        "reports_received": len(reports),
        "cohorts": rendered_cohorts,
        "compatibility_matrix": compatibility_matrix,
        "driver_versions": rendered_drivers[:100],
        "findings": _build_findings(device_rows, cohort_totals),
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
