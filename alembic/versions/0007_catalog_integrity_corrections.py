"""Enforce integration-scoped catalog relationships and nullable availability.

Revision ID: 0007_catalog_integrity_corrections
Revises: 0006_catalog_domain
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007_catalog_integrity_corrections"
down_revision: Union[str, None] = "0006_catalog_domain"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Fail without changing data if earlier writers created rows that do not
    # satisfy the new ownership rules. The operator can reconcile those rows
    # explicitly rather than this migration silently reassigning or deleting them.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM catalog_products AS product
                WHERE NOT EXISTS (
                    SELECT 1
                    FROM catalog_connections AS connection
                    WHERE connection.integration_id = product.integration_id
                      AND connection.store_id = product.store_id
                )
            ) THEN
                RAISE EXCEPTION
                    'Cannot add catalog product connection constraint: one or more products reference a store not connected to their integration';
            END IF;

            IF EXISTS (
                SELECT 1
                FROM catalog_products AS product
                WHERE product.category_id IS NOT NULL
                  AND NOT EXISTS (
                    SELECT 1
                    FROM catalog_categories AS category
                    WHERE category.id = product.category_id
                      AND category.integration_id = product.integration_id
                  )
            ) THEN
                RAISE EXCEPTION
                    'Cannot add catalog product category constraint: one or more products reference a category from another integration';
            END IF;
        END
        $$;
        """
    )

    op.create_unique_constraint(
        "uq_catalog_connections_integration_store_id",
        "catalog_connections",
        ["integration_id", "store_id"],
    )
    op.create_foreign_key(
        "fk_catalog_products_connection_integration_store",
        "catalog_products",
        "catalog_connections",
        ["integration_id", "store_id"],
        ["integration_id", "store_id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_catalog_products_category_integration",
        "catalog_products",
        "catalog_categories",
        ["category_id", "integration_id"],
        ["id", "integration_id"],
        deferrable=True,
        initially="DEFERRED",
    )

    # Existing TRUE/FALSE values are left untouched. Removing the old default
    # makes an omitted availability value persist as NULL (unknown).
    op.alter_column(
        "product_variants",
        "is_available",
        existing_type=sa.Boolean(),
        nullable=True,
        server_default=None,
    )
    op.alter_column(
        "modifier_options",
        "is_available",
        existing_type=sa.Boolean(),
        nullable=True,
        server_default=None,
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_catalog_products_category_integration",
        "catalog_products",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_catalog_products_connection_integration_store",
        "catalog_products",
        type_="foreignkey",
    )
    op.drop_constraint(
        "uq_catalog_connections_integration_store_id",
        "catalog_connections",
        type_="unique",
    )

    # The pre-0007 schema represented missing availability as TRUE. Preserve
    # explicit FALSE and TRUE values; only newly stored NULL values use that
    # legacy fallback so NOT NULL can be restored safely.
    op.execute(
        "UPDATE product_variants SET is_available = TRUE WHERE is_available IS NULL"
    )
    op.execute(
        "UPDATE modifier_options SET is_available = TRUE WHERE is_available IS NULL"
    )
    op.alter_column(
        "product_variants",
        "is_available",
        existing_type=sa.Boolean(),
        nullable=False,
        server_default=sa.true(),
    )
    op.alter_column(
        "modifier_options",
        "is_available",
        existing_type=sa.Boolean(),
        nullable=False,
        server_default=sa.true(),
    )
