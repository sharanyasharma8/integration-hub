"""Stored, normalised Windows device reliability reports."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.core.database import Base


class DeviceTelemetryReport(Base):
    __tablename__ = "device_telemetry_reports"
    __table_args__ = (
        UniqueConstraint(
            "integration_id",
            "device_id",
            "report_id",
            name="uq_device_telemetry_integration_device_report",
        ),
        CheckConstraint(
            "char_length(payload_sha256) = 64",
            name="ck_device_telemetry_payload_sha256_length",
        ),
        Index(
            "ix_device_telemetry_integration_collected",
            "integration_id",
            "collected_at",
        ),
        Index(
            "ix_device_telemetry_integration_device_collected",
            "integration_id",
            "device_id",
            "collected_at",
        ),
        Index(
            "ix_device_telemetry_integration_model",
            "integration_id",
            "manufacturer",
            "model",
            "os_build",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    integration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("integrations.id", ondelete="CASCADE"),
        nullable=False,
    )
    device_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    report_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    manufacturer: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    model: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    os_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    os_version: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    os_build: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    architecture: Mapped[str] = mapped_column(String(40), default="", nullable=False)

    drivers: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb"), nullable=False
    )
    reliability: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb"), nullable=False
    )
    power: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb"), nullable=False
    )
    etw: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb"), nullable=False
    )
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
