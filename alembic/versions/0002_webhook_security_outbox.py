"""Encrypt webhook secrets and add recoverable delivery outbox/idempotency state.

Revision ID: 0002_webhook_security_outbox
Revises: 0001_initial_schema
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.utils.webhook_secrets import decrypt_signing_secret, encrypt_signing_secret

revision: str = "0002_webhook_security_outbox"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("webhook_deliveries", sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("webhook_deliveries", sa.Column("idempotency_key", sa.String(length=255), nullable=True))
    op.add_column("webhook_deliveries", sa.Column("queue_enqueued_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("webhook_deliveries", sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True))

    connection = op.get_bind()
    connection.execute(sa.text("UPDATE webhook_deliveries SET event_id = id WHERE event_id IS NULL"))
    op.alter_column("webhook_deliveries", "event_id", nullable=False)
    op.create_unique_constraint(
        "uq_webhook_delivery_idempotency", "webhook_deliveries",
        ["webhook_id", "idempotency_key"],
    )
    op.create_index(
        "ix_webhook_deliveries_outbox", "webhook_deliveries",
        ["status", "queue_enqueued_at", "next_retry_at"],
    )
    op.create_index("ix_webhook_deliveries_event_id", "webhook_deliveries", ["event_id"])

    # Preserve existing endpoint functionality while converting plaintext secrets
    # to Fernet ciphertext. This step requires WEBHOOK_ENCRYPTION_KEY to be set.
    rows = list(connection.execute(
        sa.text("SELECT id, signing_secret FROM webhooks")
    ).mappings())
    for row in rows:
        secret = row["signing_secret"]
        if not secret.startswith("ihub-fernet:v1:"):
            connection.execute(
                sa.text("UPDATE webhooks SET signing_secret = :secret WHERE id = :id"),
                {"id": row["id"], "secret": encrypt_signing_secret(secret)},
            )


def downgrade() -> None:
    connection = op.get_bind()
    rows = list(connection.execute(
        sa.text("SELECT id, signing_secret FROM webhooks")
    ).mappings())
    for row in rows:
        secret = row["signing_secret"]
        if secret.startswith("ihub-fernet:v1:"):
            connection.execute(
                sa.text("UPDATE webhooks SET signing_secret = :secret WHERE id = :id"),
                {"id": row["id"], "secret": decrypt_signing_secret(secret)},
            )

    op.drop_index("ix_webhook_deliveries_event_id", table_name="webhook_deliveries")
    op.drop_index("ix_webhook_deliveries_outbox", table_name="webhook_deliveries")
    op.drop_constraint("uq_webhook_delivery_idempotency", "webhook_deliveries", type_="unique")
    op.drop_column("webhook_deliveries", "processing_started_at")
    op.drop_column("webhook_deliveries", "queue_enqueued_at")
    op.drop_column("webhook_deliveries", "idempotency_key")
    op.drop_column("webhook_deliveries", "event_id")
