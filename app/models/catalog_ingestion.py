"""Durable catalog ingestion runs and per-record outcomes."""
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.core.database import Base


class CatalogIngestionRun(Base):
    __tablename__ = "catalog_ingestion_runs"
    __table_args__ = (
        UniqueConstraint(
            "integration_id", "request_idempotency_key",
            name="uq_catalog_ingestion_runs_integration_idempotency",
        ),
        CheckConstraint(
            "status IN ('pending', 'processing', 'completed', 'completed_with_errors', "
            "'failed', 'cancelled')",
            name="ck_catalog_ingestion_runs_status",
        ),
        CheckConstraint("char_length(payload_hash) = 64", name="ck_catalog_ingestion_runs_payload_hash_length"),
        CheckConstraint(
            "(status = 'processing' AND lease_token IS NOT NULL AND lease_expires_at IS NOT NULL) "
            "OR (status <> 'processing' AND lease_token IS NULL AND lease_expires_at IS NULL)",
            name="ck_catalog_ingestion_runs_processing_lease",
        ),
        CheckConstraint("received_record_count >= 0", name="ck_catalog_ingestion_runs_received_nonnegative"),
        CheckConstraint("successful_record_count >= 0", name="ck_catalog_ingestion_runs_successful_nonnegative"),
        CheckConstraint("rejected_record_count >= 0", name="ck_catalog_ingestion_runs_rejected_nonnegative"),
        CheckConstraint("skipped_record_count >= 0", name="ck_catalog_ingestion_runs_skipped_nonnegative"),
        CheckConstraint("failed_record_count >= 0", name="ck_catalog_ingestion_runs_failed_nonnegative"),
        Index("ix_catalog_ingestion_runs_integration_started", "integration_id", "started_at"),
        Index("ix_catalog_ingestion_runs_status_started", "status", "started_at"),
        Index(
            "ix_catalog_ingestion_runs_status_lease_expires",
            "status",
            "lease_expires_at",
            postgresql_where=text("status = 'processing'"),
        ),
        Index("ix_catalog_ingestion_runs_replay_of", "replay_of_run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    integration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("integrations.id", ondelete="CASCADE"), nullable=False
    )
    request_idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    partner_schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_catalog_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text(" '{}'::jsonb "), nullable=False
    )
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default="pending", server_default=text("'pending'"), nullable=False
    )
    lease_token: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    received_record_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    successful_record_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    rejected_record_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    skipped_record_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    failed_record_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    error_info: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    replay_of_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("catalog_ingestion_runs.id", ondelete="SET NULL"),
        nullable=True,
    )

    integration: Mapped["Integration"] = relationship("Integration")  # noqa: F821
    records: Mapped[list["CatalogIngestionRecord"]] = relationship(
        "CatalogIngestionRecord", back_populates="run",
        cascade="all, delete-orphan", passive_deletes=True,
    )
    replayed_from: Mapped["CatalogIngestionRun | None"] = relationship(
        "CatalogIngestionRun",
        remote_side="CatalogIngestionRun.id",
        foreign_keys=[replay_of_run_id],
        back_populates="replays",
    )
    replays: Mapped[list["CatalogIngestionRun"]] = relationship(
        "CatalogIngestionRun", foreign_keys=[replay_of_run_id], back_populates="replayed_from"
    )


class CatalogIngestionRecord(Base):
    __tablename__ = "catalog_ingestion_records"
    __table_args__ = (
        UniqueConstraint("run_id", "record_index", name="uq_catalog_ingestion_records_run_index"),
        CheckConstraint("record_index >= 0", name="ck_catalog_ingestion_records_index_nonnegative"),
        CheckConstraint(
            "outcome_status IN ('created', 'updated', 'unchanged', 'stale', "
            "'rejected', 'failed', 'skipped')",
            name="ck_catalog_ingestion_records_outcome_status",
        ),
        Index("ix_catalog_ingestion_records_run_status", "run_id", "outcome_status"),
        Index("ix_catalog_ingestion_records_external_product_id", "external_product_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("catalog_ingestion_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    record_index: Mapped[int] = mapped_column(Integer, nullable=False)
    external_product_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    raw_record: Mapped[Any] = mapped_column(JSONB, nullable=False)
    outcome_status: Mapped[str] = mapped_column(String(32), nullable=False)
    validation_errors: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb"), nullable=False
    )
    processing_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    processing_completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    run: Mapped["CatalogIngestionRun"] = relationship("CatalogIngestionRun", back_populates="records")
