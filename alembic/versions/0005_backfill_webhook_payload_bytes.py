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
    # Alembic's migration version remains the source of truth; this NOTICE
    # records measured work in the deployment log without exposing row data.
    op.execute(
        sa.text("SELECT 1")
    )
    print(f"Backfilled {total_backfilled} webhook payload bodies in batches of {_BATCH_SIZE}.")


def downgrade() -> None:
    op.alter_column(
        "webhook_deliveries",
        "payload_body",
        existing_type=sa.LargeBinary(),
        nullable=True,
    )
