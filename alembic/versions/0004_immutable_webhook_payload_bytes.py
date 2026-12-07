"""Persist immutable canonical request bytes for cross-language workers.

Revision ID: 0004_immutable_webhook_payload_bytes
Revises: 0003_delivery_worker_leases
"""
import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004_immutable_webhook_payload_bytes"
down_revision: Union[str, None] = "0003_delivery_worker_leases"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _serialize_legacy_payload(payload: object) -> bytes:
    """Freeze the original Python canonical-JSON representation for old rows."""
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")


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

    connection = op.get_bind()
    while True:
        rows = connection.execute(
            sa.text(
                "SELECT id, payload FROM webhook_deliveries "
                "WHERE payload_body IS NULL ORDER BY id LIMIT :batch_size"
            ),
            {"batch_size": 500},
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
                "SET payload_body = :body WHERE id = :delivery_id"
            ),
            updates,
        )

    op.alter_column(
        "webhook_deliveries",
        "payload_body",
        existing_type=sa.LargeBinary(),
        nullable=False,
    )


def downgrade() -> None:
    op.drop_column("webhook_deliveries", "payload_format_version")
    op.drop_column("webhook_deliveries", "payload_body")
