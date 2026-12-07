"""Add fenced delivery-worker leases for safe concurrent processing.

Revision ID: 0003_delivery_worker_leases
Revises: 0002_webhook_security_outbox
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_delivery_worker_leases"
down_revision: Union[str, None] = "0002_webhook_security_outbox"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "webhook_deliveries",
        sa.Column("lease_token", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "webhook_deliveries",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_webhook_deliveries_lease",
        "webhook_deliveries",
        ["status", "lease_expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_webhook_deliveries_lease", table_name="webhook_deliveries")
    op.drop_column("webhook_deliveries", "lease_expires_at")
    op.drop_column("webhook_deliveries", "lease_token")
