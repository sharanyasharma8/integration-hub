"""Expand delivery rows for immutable request bytes and bridge legacy writers.

Revision ID: 0004_payload_body_v1
Revises: 0003_delivery_worker_leases

This is the additive/expand step. It intentionally leaves payload_body nullable
so this revision can be committed before existing rows are backfilled.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004_payload_body_v1"
down_revision: Union[str, None] = "0003_delivery_worker_leases"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "webhook_deliveries",
        sa.Column("payload_body", sa.LargeBinary(), nullable=True),
    )
    op.add_column(
        "webhook_deliveries",
        sa.Column(
            "payload_format_version",
            sa.SmallInteger(),
            server_default=sa.text("1"),
            nullable=False,
        ),
    )

    # Old API instances do not know payload_body. Their INSERT statements omit
    # that field; the trigger records PostgreSQL's JSONB text as format 2.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION integrationhub_fill_legacy_payload_body()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NEW.payload_body IS NULL THEN
                NEW.payload_body := convert_to(NEW.payload::text, 'UTF8');
                NEW.payload_format_version := 2;
            END IF;
            RETURN NEW;
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_webhook_deliveries_payload_compat
        BEFORE INSERT ON webhook_deliveries
        FOR EACH ROW
        EXECUTE FUNCTION integrationhub_fill_legacy_payload_body();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_webhook_deliveries_payload_compat ON webhook_deliveries")
    op.execute("DROP FUNCTION IF EXISTS integrationhub_fill_legacy_payload_body()")
    op.drop_column("webhook_deliveries", "payload_format_version")
    op.drop_column("webhook_deliveries", "payload_body")
