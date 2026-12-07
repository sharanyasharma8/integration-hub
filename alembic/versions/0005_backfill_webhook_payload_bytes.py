"""Backfill immutable payload bytes in batches and enforce NOT NULL.

Revision ID: 0005_payload_body_backfill
Revises: 0004_payload_body_v1
"""
import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005_payload_body_backfill"
down_revision: Union[str, None] = "0004_payload_body_v1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_BATCH_SIZE = 500


def _serialize_legacy_payload(payload: object) -> bytes:
    """Freeze the version-1 Python canonical-JSON representation for old rows."""
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")


def upgrade() -> None:
    connection = op.get_bind()
    total_backfilled = 0

    while True:
        rows = connection.execute(
            sa.text(
                "SELECT id, payload FROM webhook_deliveries "
                "WHERE payload_body IS NULL ORDER BY id LIMIT :batch_size"
            ),
            {"batch_size": _BATCH_SIZE},
        ).mappings().all()
        if not rows:
            break

        updates = [
            {"delivery_id": row["id"], "body": _serialize_legacy_payload(row["payload"])}
            for row in rows
        ]
        connection.execute(
            sa.text(
                "UPDATE webhook_deliveries "
                "SET payload_body = :body, payload_format_version = 1 "
                "WHERE id = :delivery_id AND payload_body IS NULL"
            ),
            updates,
        )
        total_backfilled += len(updates)

    op.alter_column(
        "webhook_deliveries",
        "payload_body",
        existing_type=sa.LargeBinary(),
        nullable=False,
    )

    # Event payload identity is immutable after ingestion. Status/result and
    # lease columns remain independently updatable by the delivery workers.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION integrationhub_reject_payload_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        AS '
        BEGIN
            IF NEW.payload IS DISTINCT FROM OLD.payload
               OR NEW.payload_body IS DISTINCT FROM OLD.payload_body
               OR NEW.payload_format_version IS DISTINCT FROM OLD.payload_format_version THEN
                RAISE EXCEPTION ''webhook delivery payload is immutable'';
            END IF;
            RETURN NEW;
        END;
        ';
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_webhook_deliveries_payload_immutable
        BEFORE UPDATE OF payload, payload_body, payload_format_version
        ON webhook_deliveries
        FOR EACH ROW
        EXECUTE FUNCTION integrationhub_reject_payload_mutation();
        """
    )
    print(f"Backfilled {total_backfilled} webhook payload bodies in batches of {_BATCH_SIZE}.")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_webhook_deliveries_payload_immutable ON webhook_deliveries")
    op.execute("DROP FUNCTION IF EXISTS integrationhub_reject_payload_mutation()")
    op.alter_column(
        "webhook_deliveries",
        "payload_body",
        existing_type=sa.LargeBinary(),
        nullable=True,
    )
