"""Add the canonical merchant and catalog domain.

Revision ID: 0006_catalog_domain
Revises: 0005_payload_body_backfill
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_catalog_domain"
down_revision: Union[str, None] = "0005_payload_body_backfill"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "merchants",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "owner_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE", name="fk_merchants_owner_id_users"),
            nullable=False,
        ),
        sa.Column("external_merchant_id", sa.String(255), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("owner_id", "external_merchant_id", name="uq_merchants_owner_external_id"),
    )

    op.create_table(
        "stores",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "merchant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("merchants.id", ondelete="CASCADE", name="fk_stores_merchant_id_merchants"),
            nullable=False,
        ),
        sa.Column("external_store_id", sa.String(255), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("currency_code", sa.String(3), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("merchant_id", "external_store_id", name="uq_stores_merchant_external_id"),
        sa.UniqueConstraint("id", "merchant_id", name="uq_stores_id_merchant_id"),
        sa.CheckConstraint("char_length(currency_code) = 3", name="ck_stores_currency_code_length"),
    )
    op.create_index("ix_stores_merchant_id", "stores", ["merchant_id"])

    op.create_table(
        "catalog_connections",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "integration_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("integrations.id", ondelete="CASCADE", name="fk_catalog_connections_integration_id_integrations"),
            nullable=False,
        ),
        sa.Column("merchant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("store_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("partner_type", sa.String(64), nullable=False),
        sa.Column("partner_schema_version", sa.String(64), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_successful_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("integration_id", name="uq_catalog_connections_integration_id"),
        sa.ForeignKeyConstraint(
            ["store_id", "merchant_id"],
            ["stores.id", "stores.merchant_id"],
            name="fk_catalog_connections_store_merchant",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_catalog_connections_merchant_id", "catalog_connections", ["merchant_id"])
    op.create_index("ix_catalog_connections_store_id", "catalog_connections", ["store_id"])

    op.create_table(
        "catalog_categories",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "integration_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("integrations.id", ondelete="CASCADE", name="fk_catalog_categories_integration_id_integrations"),
            nullable=False,
        ),
        sa.Column("external_category_id", sa.String(255), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("canonical_category_key", sa.String(128), nullable=True),
        sa.Column("is_mapped", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("integration_id", "external_category_id", name="uq_catalog_categories_integration_external_id"),
        sa.UniqueConstraint("id", "integration_id", name="uq_catalog_categories_id_integration_id"),
        sa.CheckConstraint(
            "NOT is_mapped OR canonical_category_key IS NOT NULL",
            name="ck_catalog_categories_mapped_requires_key",
        ),
    )
    op.create_index("ix_catalog_categories_canonical_key", "catalog_categories", ["canonical_category_key"])
    op.create_index("ix_catalog_categories_integration_id", "catalog_categories", ["integration_id"])

    op.create_table(
        "catalog_products",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "integration_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("integrations.id", ondelete="CASCADE", name="fk_catalog_products_integration_id_integrations"),
            nullable=False,
        ),
        sa.Column(
            "store_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("stores.id", ondelete="CASCADE", name="fk_catalog_products_store_id_stores"),
            nullable=False,
        ),
        sa.Column("external_product_id", sa.String(255), nullable=False),
        sa.Column("name", sa.String(500), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("price_amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("currency_code", sa.String(3), nullable=False),
        sa.Column("availability_status", sa.String(32), nullable=False),
        sa.Column(
            "category_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("catalog_categories.id", ondelete="SET NULL", name="fk_catalog_products_category_id_catalog_categories"),
            nullable=True,
        ),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_ingested_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("integration_id", "external_product_id", name="uq_catalog_products_integration_external_id"),
        sa.CheckConstraint("price_amount >= 0", name="ck_catalog_products_price_nonnegative"),
        sa.CheckConstraint("char_length(currency_code) = 3", name="ck_catalog_products_currency_code_length"),
        sa.CheckConstraint(
            "availability_status IN ('available', 'unavailable', 'in_stock', "
            "'out_of_stock', 'preorder', 'discontinued', 'unknown')",
            name="ck_catalog_products_availability_status",
        ),
        sa.CheckConstraint("char_length(content_hash) = 64", name="ck_catalog_products_content_hash_length"),
    )
    op.create_index("ix_catalog_products_store_id", "catalog_products", ["store_id"])
    op.create_index("ix_catalog_products_category_id", "catalog_products", ["category_id"])
    op.create_index("ix_catalog_products_availability", "catalog_products", ["availability_status"])
    op.create_index("ix_catalog_products_integration_store", "catalog_products", ["integration_id", "store_id"])

    op.create_table(
        "product_variants",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "product_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("catalog_products.id", ondelete="CASCADE", name="fk_product_variants_product_id_catalog_products"),
            nullable=False,
        ),
        sa.Column("external_variant_id", sa.String(255), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("sku", sa.String(128), nullable=True),
        sa.Column("price_override", sa.Numeric(12, 2), nullable=True),
        sa.Column("is_available", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("product_id", "external_variant_id", name="uq_product_variants_product_external_id"),
        sa.CheckConstraint(
            "price_override IS NULL OR price_override >= 0",
            name="ck_product_variants_price_override_nonnegative",
        ),
    )
    op.create_index("ix_product_variants_sku", "product_variants", ["sku"])

    op.create_table(
        "modifier_groups",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "product_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("catalog_products.id", ondelete="CASCADE", name="fk_modifier_groups_product_id_catalog_products"),
            nullable=False,
        ),
        sa.Column("external_group_id", sa.String(255), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("minimum_selections", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("maximum_selections", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("is_required", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("product_id", "external_group_id", name="uq_modifier_groups_product_external_id"),
        sa.CheckConstraint("minimum_selections >= 0", name="ck_modifier_groups_minimum_nonnegative"),
        sa.CheckConstraint("maximum_selections >= minimum_selections", name="ck_modifier_groups_selection_range"),
    )
    op.create_index("ix_modifier_groups_product_id", "modifier_groups", ["product_id"])

    op.create_table(
        "modifier_options",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "modifier_group_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("modifier_groups.id", ondelete="CASCADE", name="fk_modifier_options_group_id_modifier_groups"),
            nullable=False,
        ),
        sa.Column("external_option_id", sa.String(255), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("price_adjustment", sa.Numeric(12, 2), server_default=sa.text("0"), nullable=False),
        sa.Column("is_available", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("modifier_group_id", "external_option_id", name="uq_modifier_options_group_external_id"),
        sa.CheckConstraint("price_adjustment >= 0", name="ck_modifier_options_price_adjustment_nonnegative"),
    )
    op.create_index("ix_modifier_options_group_id", "modifier_options", ["modifier_group_id"])

    op.create_table(
        "catalog_ingestion_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "integration_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("integrations.id", ondelete="CASCADE", name="fk_catalog_ingestion_runs_integration_id_integrations"),
            nullable=False,
        ),
        sa.Column("request_idempotency_key", sa.String(255), nullable=False),
        sa.Column("partner_schema_version", sa.String(64), nullable=False),
        sa.Column("raw_catalog_snapshot", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_record_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("successful_record_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("rejected_record_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("skipped_record_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("failed_record_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("error_info", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "replay_of_run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("catalog_ingestion_runs.id", ondelete="SET NULL", name="fk_catalog_ingestion_runs_replay_of_run_id"),
            nullable=True,
        ),
        sa.UniqueConstraint(
            "integration_id", "request_idempotency_key",
            name="uq_catalog_ingestion_runs_integration_idempotency",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'completed', 'completed_with_errors', 'failed', 'cancelled')",
            name="ck_catalog_ingestion_runs_status",
        ),
        sa.CheckConstraint("char_length(payload_hash) = 64", name="ck_catalog_ingestion_runs_payload_hash_length"),
        sa.CheckConstraint("received_record_count >= 0", name="ck_catalog_ingestion_runs_received_nonnegative"),
        sa.CheckConstraint("successful_record_count >= 0", name="ck_catalog_ingestion_runs_successful_nonnegative"),
        sa.CheckConstraint("rejected_record_count >= 0", name="ck_catalog_ingestion_runs_rejected_nonnegative"),
        sa.CheckConstraint("skipped_record_count >= 0", name="ck_catalog_ingestion_runs_skipped_nonnegative"),
        sa.CheckConstraint("failed_record_count >= 0", name="ck_catalog_ingestion_runs_failed_nonnegative"),
    )
    op.create_index("ix_catalog_ingestion_runs_integration_started", "catalog_ingestion_runs", ["integration_id", "started_at"])
    op.create_index("ix_catalog_ingestion_runs_status_started", "catalog_ingestion_runs", ["status", "started_at"])
    op.create_index("ix_catalog_ingestion_runs_replay_of", "catalog_ingestion_runs", ["replay_of_run_id"])

    op.create_table(
        "catalog_ingestion_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("catalog_ingestion_runs.id", ondelete="CASCADE", name="fk_catalog_ingestion_records_run_id_catalog_ingestion_runs"),
            nullable=False,
        ),
        sa.Column("record_index", sa.Integer(), nullable=False),
        sa.Column("external_product_id", sa.String(255), nullable=True),
        sa.Column("raw_record", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("outcome_status", sa.String(32), nullable=False),
        sa.Column("validation_errors", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("processing_completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("run_id", "record_index", name="uq_catalog_ingestion_records_run_index"),
        sa.CheckConstraint("record_index >= 0", name="ck_catalog_ingestion_records_index_nonnegative"),
        sa.CheckConstraint(
            "outcome_status IN ('created', 'updated', 'unchanged', 'stale', 'rejected', 'failed', 'skipped')",
            name="ck_catalog_ingestion_records_outcome_status",
        ),
    )
    op.create_index("ix_catalog_ingestion_records_run_status", "catalog_ingestion_records", ["run_id", "outcome_status"])
    op.create_index("ix_catalog_ingestion_records_external_product_id", "catalog_ingestion_records", ["external_product_id"])


def downgrade() -> None:
    op.drop_table("catalog_ingestion_records")
    op.drop_table("catalog_ingestion_runs")
    op.drop_table("modifier_options")
    op.drop_table("modifier_groups")
    op.drop_table("product_variants")
    op.drop_table("catalog_products")
    op.drop_table("catalog_categories")
    op.drop_table("catalog_connections")
    op.drop_table("stores")
    op.drop_table("merchants")
