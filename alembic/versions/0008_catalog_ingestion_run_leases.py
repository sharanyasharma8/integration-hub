"""Add fenced leases to synchronous catalog ingestion runs.

Revision ID: 0008_catalog_ingestion_run_leases
Revises: 0007_catalog_integrity
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008_catalog_ingestion_run_leases"
down_revision: Union[str, None] = "0007_catalog_integrity"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "catalog_ingestion_runs",
        sa.Column("lease_token", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "catalog_ingestion_runs",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )

    # Give runs already processing at deployment a full lease grace period.
    # This avoids recovering a legitimately running pre-migration request
    # immediately after the schema change.
    op.execute(
        """
        UPDATE catalog_ingestion_runs
        SET lease_token = gen_random_uuid(),
            lease_expires_at = now() + interval '5 minutes'
        WHERE status = 'processing'
        """
    )

    op.create_check_constraint(
        "ck_catalog_ingestion_runs_processing_lease",
        "catalog_ingestion_runs",
        "(status = 'processing' AND lease_token IS NOT NULL AND lease_expires_at IS NOT NULL) "
        "OR (status <> 'processing' AND lease_token IS NULL AND lease_expires_at IS NULL)",
    )
    op.create_index(
        "ix_catalog_ingestion_runs_status_lease_expires",
        "catalog_ingestion_runs",
        ["status", "lease_expires_at"],
        postgresql_where=sa.text("status = 'processing'"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_catalog_ingestion_runs_status_lease_expires",
        table_name="catalog_ingestion_runs",
    )
    op.drop_constraint(
        "ck_catalog_ingestion_runs_processing_lease",
        "catalog_ingestion_runs",
        type_="check",
    )
    op.drop_column("catalog_ingestion_runs", "lease_expires_at")
    op.drop_column("catalog_ingestion_runs", "lease_token")
