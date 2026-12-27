"""Add least-privilege scopes to integration API keys.

Revision ID: 0009_api_key_scopes
Revises: 0008_catalog_ingest_lease
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009_api_key_scopes"
down_revision: Union[str, None] = "0008_catalog_ingest_lease"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "api_keys",
        sa.Column(
            "scopes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    # Existing API keys were only accepted by the event-trigger endpoint.
    # Preserve their effective access while making that access explicit.
    op.execute(
        "UPDATE api_keys SET scopes = '[\"events:trigger\"]'::jsonb WHERE scopes IS NULL"
    )
    op.alter_column("api_keys", "scopes", nullable=False)
    op.alter_column(
        "api_keys",
        "scopes",
        server_default=sa.text("""'["events:trigger"]'::jsonb"""),
    )


def downgrade() -> None:
    op.drop_column("api_keys", "scopes")
