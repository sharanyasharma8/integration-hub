"""Validated request and response models for Windows device telemetry."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DeviceDescriptor(StrictModel):
    manufacturer: str = Field(default="", max_length=160)
    model: str = Field(default="", max_length=160)
    os_name: str = Field(default="", max_length=160)
    os_version: str = Field(default="", max_length=80)
    os_build: str = Field(default="", max_length=40)
    architecture: str = Field(default="", max_length=40)


class DriverInventoryItem(StrictModel):
    name: str = Field(default="", max_length=200)
    device_class: str = Field(default="", max_length=80)
    provider: str = Field(default="", max_length=160)
    version: str = Field(default="", max_length=80)
    date: str = Field(default="", max_length=40)


class ReliabilityMetrics(StrictModel):
    sample_window_hours: int = Field(ge=1, le=8760)
    crash_count: int = Field(default=0, ge=0, le=1_000_000)
    app_hang_count: int = Field(default=0, ge=0, le=1_000_000)
    unexpected_shutdown_count: int = Field(default=0, ge=0, le=1_000_000)
    driver_error_count: int = Field(default=0, ge=0, le=1_000_000)
    whea_error_count: int = Field(default=0, ge=0, le=1_000_000)
    events_scanned: int = Field(default=0, ge=0, le=1_000_000)
    logs_read: list[str] = Field(default_factory=list, max_length=5)
    logs_unavailable: list[str] = Field(default_factory=list, max_length=5)


class PowerMetrics(StrictModel):
    battery_present: bool = False
    ac_connected: bool | None = None
    charging: bool | None = None
    discharging: bool | None = None
    design_capacity_mwh: int | None = Field(default=None, ge=0, le=10_000_000)
    full_charge_capacity_mwh: int | None = Field(default=None, ge=0, le=10_000_000)
    remaining_capacity_mwh: int | None = Field(default=None, ge=0, le=10_000_000)
    discharge_rate_mw: int | None = Field(default=None, ge=0, le=10_000_000)
    active_power_scheme: str = Field(default="", max_length=240)


class ETWMetrics(StrictModel):
    trace_profile: str | None = Field(default=None, max_length=80)
    trace_duration_seconds: int | None = Field(default=None, ge=0, le=300)
    events_total: int = Field(default=0, ge=0, le=10_000_000)
    provider_counts: dict[str, int] = Field(default_factory=dict)
    category_counts: dict[str, int] = Field(default_factory=dict)
    trace_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    trace_file: str | None = Field(default=None, max_length=160)

    @field_validator("provider_counts", "category_counts")
    @classmethod
    def validate_counts(cls, value: dict[str, int]) -> dict[str, int]:
        if len(value) > 30 or any(count < 0 or count > 10_000_000 for count in value.values()):
            raise ValueError("ETW counts must be non-negative and contain at most 30 entries.")
        if any(len(name) > 160 for name in value):
            raise ValueError("ETW provider/category names must be at most 160 characters.")
        return value


class DeviceTelemetryReportRequest(StrictModel):
    schema_version: str = Field(pattern=r"^[0-9]+\.[0-9]+$", max_length=32)
    report_id: uuid.UUID
    device_id: uuid.UUID
    collected_at: datetime
    device: DeviceDescriptor
    drivers: list[DriverInventoryItem] = Field(default_factory=list, max_length=200)
    reliability: ReliabilityMetrics
    power: PowerMetrics = Field(default_factory=PowerMetrics)
    etw: ETWMetrics = Field(default_factory=ETWMetrics)

    @field_validator("collected_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("collected_at must include a timezone.")
        return value


class DeviceTelemetryIngestResponse(BaseModel):
    id: uuid.UUID
    report_id: uuid.UUID
    device_id: uuid.UUID
    collected_at: datetime
    reused: bool = False


class FleetCohort(BaseModel):
    manufacturer: str
    model: str
    os_name: str
    os_version: str
    os_build: str
    architecture: str
    devices: int
    reports: int
    crash_count: int
    app_hang_count: int
    unexpected_shutdown_count: int
    driver_error_count: int
    whea_error_count: int
    driver_etw_event_count: int
    power_etw_event_count: int
    reliability_etw_event_count: int
    sample_device_days: float
    crash_rate_per_device_day: float | None = None
    app_hang_rate_per_device_day: float | None = None
    driver_error_rate_per_device_day: float | None = None
    average_battery_health_percent: float | None = None
    average_discharge_rate_mw: float | None = None
    driver_version_count: int = 0


class CompatibilityCell(BaseModel):
    manufacturer: str
    model: str
    os_name: str
    os_version: str
    os_build: str
    architecture: str
    devices: int
    driver_version_count: int
    crash_rate_per_device_day: float | None = None
    driver_error_rate_per_device_day: float | None = None
    average_battery_health_percent: float | None = None
    average_discharge_rate_mw: float | None = None


class FleetFinding(BaseModel):
    scope: str
    metric: str
    target: dict[str, str]
    target_devices: int
    target_events: int
    target_sample_device_days: float
    target_rate_per_device_day: float | None = None
    comparison_scope: str
    comparison_devices: int
    comparison_events: int
    comparison_sample_device_days: float
    comparison_rate_per_device_day: float | None = None
    classification: str
    note: str


class FleetDriverVersion(BaseModel):
    name: str
    provider: str
    version: str
    devices: int
    driver_error_count: int = 0
    sample_device_days: float = 0
    driver_error_rate_per_device_day: float | None = None


class FleetSummaryResponse(BaseModel):
    window_days: int
    devices_reporting: int
    reports_received: int
    cohorts: list[FleetCohort]
    compatibility_matrix: list[CompatibilityCell] = Field(default_factory=list)
    driver_versions: list[FleetDriverVersion]
    findings: list[FleetFinding] = Field(default_factory=list)
    generated_at: datetime
