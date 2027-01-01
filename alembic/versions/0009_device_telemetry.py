"""Create normalised Windows device telemetry report storage.

Revision ID: 0009_device_telemetry
Revises: 0008_catalog_ingest_lease
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009_device_telemetry"
down_revision: Union[str, None] = "0008_catalog_ingest_lease"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "device_telemetry_reports",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "integration_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("integrations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("device_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("schema_version", sa.String(length=32), nullable=False),
        sa.Column("collected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("manufacturer", sa.String(length=160), server_default="", nullable=False),
        sa.Column("model", sa.String(length=160), server_default="", nullable=False),
        sa.Column("os_name", sa.String(length=160), server_default="", nullable=False),
        sa.Column("os_version", sa.String(length=80), server_default="", nullable=False),
        sa.Column("os_build", sa.String(length=40), server_default="", nullable=False),
        sa.Column("architecture", sa.String(length=40), server_default="", nullable=False),
        sa.Column(
            "drivers",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "reliability",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "power",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "etw",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "integration_id",
            "device_id",
            "report_id",
            name="uq_device_telemetry_integration_device_report",
        ),
        sa.CheckConstraint(
            "char_length(payload_sha256) = 64",
            name="ck_device_telemetry_payload_sha256_length",
        ),
    )
    op.create_index(
        "ix_device_telemetry_integration_collected",
        "device_telemetry_reports",
        ["integration_id", "collected_at"],
    )
    op.create_index(
        "ix_device_telemetry_integration_device_collected",
        "device_telemetry_reports",
        ["integration_id", "device_id", "collected_at"],
    )
    op.create_index(
        "ix_device_telemetry_integration_model",
        "device_telemetry_reports",
        ["integration_id", "manufacturer", "model", "os_build"],
    )


def downgrade() -> None:
    op.drop_index("ix_device_telemetry_integration_model", table_name="device_telemetry_reports")
    op.drop_index(
        "ix_device_telemetry_integration_device_collected",
        table_name="device_telemetry_reports",
    )
    op.drop_index(
        "ix_device_telemetry_integration_collected",
        table_name="device_telemetry_reports",
    )
    op.drop_table("device_telemetry_reports")
