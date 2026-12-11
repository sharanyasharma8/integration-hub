"""PostgreSQL-backed tests for catalog model constraints and relationships."""
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import delete, func, inspect, select
from sqlalchemy.exc import IntegrityError

from app.core.database import Base, SessionLocal, engine
from app.models.catalog import (
    CatalogCategory,
    CatalogProduct,
    ModifierGroup,
    ModifierOption,
    ProductVariant,
)
from app.models.catalog_connection import CatalogConnection
from app.models.catalog_ingestion import CatalogIngestionRecord, CatalogIngestionRun
from app.models.integration import Integration
from app.models.merchant import Merchant
from app.models.store import Store
from app.models.user import User


def _create_owner_and_integration(db):
    owner = User(
        email=f"{uuid.uuid4()}@example.test",
        hashed_password="catalog-test-hash",
        full_name="Catalog test",
    )
    db.add(owner)
    db.flush()
    integration = Integration(owner_id=owner.id, name="catalog test integration")
    db.add(integration)
    db.flush()
    return owner, integration


def _delete_owner(owner_id):
    db = SessionLocal()
    try:
        db.execute(delete(User).where(User.id == owner_id))
        db.commit()
    finally:
        db.close()


def _new_product(integration, store, external_id="product-1"):
    return CatalogProduct(
        integration_id=integration.id,
        store_id=store.id,
        external_product_id=external_id,
        name="Catalog item",
        description="Sample item",
        price_amount=Decimal("12.34"),
        currency_code="USD",
        availability_status="in_stock",
        content_hash="a" * 64,
    )


def test_catalog_entities_relationships_decimal_jsonb_and_timestamps():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration = _create_owner_and_integration(db)
        owner_id = owner.id
        merchant = Merchant(
            owner_id=owner.id, external_merchant_id="merchant-1", name="Merchant"
        )
        db.add(merchant)
        db.flush()
        store = Store(
            merchant_id=merchant.id,
            external_store_id="store-1",
            name="Main store",
            currency_code="USD",
        )
        db.add(store)
        db.flush()
        connection = CatalogConnection(
            integration_id=integration.id,
            merchant_id=merchant.id,
            store_id=store.id,
            partner_type="sample_partner",
            partner_schema_version="1.0",
        )
        category = CatalogCategory(
            integration_id=integration.id,
            external_category_id="uncategorized-1",
            name="Partner category",
            canonical_category_key=None,
            is_mapped=False,
        )
        db.add_all([connection, category])
        db.flush()
        product = _new_product(integration, store)
        product.category = category
        product.source_updated_at = datetime(2026, 12, 10, tzinfo=timezone.utc)
        variant = ProductVariant(
            external_variant_id="variant-1",
            name="Large",
            sku="L-001",
            price_override=Decimal("14.50"),
            is_available=True,
        )
        group = ModifierGroup(
            external_group_id="size",
            name="Size",
            minimum_selections=1,
            maximum_selections=2,
            is_required=True,
            options=[
                ModifierOption(
                    external_option_id="large",
                    name="Large",
                    price_adjustment=Decimal("2.25"),
                    is_available=True,
                )
            ],
        )
        product.variants.append(variant)
        product.modifier_groups.append(group)

        run = CatalogIngestionRun(
            integration_id=integration.id,
            request_idempotency_key=f"catalog-{uuid.uuid4()}",
            partner_schema_version="1.0",
            raw_catalog_snapshot={"catalog": [{"id": "product-1"}]},
            payload_hash="b" * 64,
            status="processing",
            received_record_count=1,
        )
        run.records.append(
            CatalogIngestionRecord(
                record_index=0,
                external_product_id="product-1",
                raw_record={"id": "product-1", "price": "12.34"},
                outcome_status="created",
                validation_errors=[],
            )
        )
        db.add_all([product, run])
        db.commit()

        db.refresh(product)
        db.refresh(run)
        assert product.price_amount == Decimal("12.34")
        assert product.variants[0].price_override == Decimal("14.50")
        assert product.modifier_groups[0].options[0].price_adjustment == Decimal("2.25")
        assert product.source_updated_at == datetime(2026, 12, 10, tzinfo=timezone.utc)
        assert product.category is not None and product.category.is_mapped is False
        assert store.catalog_products[0].id == product.id
        assert connection.merchant_id == merchant.id
        assert run.status == "processing"
        assert run.raw_catalog_snapshot["catalog"][0]["id"] == "product-1"
        assert run.records[0].raw_record["price"] == "12.34"
        assert run.records[0].outcome_status == "created"
        assert run.started_at.tzinfo is not None
        assert run.records[0].created_at.tzinfo is not None
    finally:
        db.rollback()
        db.close()
        if owner_id is not None:
            _delete_owner(owner_id)


def test_external_identifiers_are_unique_only_within_their_parent_scope():
    owner_ids = []
    db = SessionLocal()
    try:
        owner, integration = _create_owner_and_integration(db)
        other_owner, other_integration = _create_owner_and_integration(db)
        owner_ids.extend([owner.id, other_owner.id])
        merchant = Merchant(
            owner_id=owner.id, external_merchant_id="shared-merchant", name="One"
        )
        other_merchant = Merchant(
            owner_id=other_owner.id, external_merchant_id="shared-merchant", name="Two"
        )
        db.add_all([merchant, other_merchant])
        db.flush()
        store = Store(
            merchant_id=merchant.id, external_store_id="shared-store",
            name="One", currency_code="USD",
        )
        other_store = Store(
            merchant_id=other_merchant.id, external_store_id="shared-store",
            name="Two", currency_code="USD",
        )
        db.add_all([store, other_store])
        db.flush()
        db.add_all([
            _new_product(integration, store, "same-product-id"),
            _new_product(other_integration, other_store, "same-product-id"),
        ])
        db.flush()

        with pytest.raises(IntegrityError):
            with db.begin_nested():
                db.add(
                    Merchant(
                        owner_id=owner.id,
                        external_merchant_id="shared-merchant",
                        name="Duplicate",
                    )
                )
                db.flush()

        with pytest.raises(IntegrityError):
            with db.begin_nested():
                db.add(
                    Store(
                        merchant_id=merchant.id,
                        external_store_id="shared-store",
                        name="Duplicate store",
                        currency_code="USD",
                    )
                )
                db.flush()

        with pytest.raises(IntegrityError):
            with db.begin_nested():
                db.add(_new_product(integration, store, "same-product-id"))
                db.flush()
        db.commit()
    finally:
        db.rollback()
        db.close()
        for owner_id in owner_ids:
            _delete_owner(owner_id)

def test_variant_modifier_and_catalog_connection_uniqueness_constraints():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration = _create_owner_and_integration(db)
        owner_id = owner.id
        merchant = Merchant(owner_id=owner.id, external_merchant_id="m", name="Merchant")
        db.add(merchant)
        db.flush()
        store = Store(
            merchant_id=merchant.id, external_store_id="s", name="Store", currency_code="USD"
        )
        db.add(store)
        db.flush()
        connection = CatalogConnection(
            integration_id=integration.id, merchant_id=merchant.id, store_id=store.id,
            partner_type="partner", partner_schema_version="1",
        )
        product = _new_product(integration, store)
        product.variants.append(ProductVariant(external_variant_id="v", name="Variant"))
        group = ModifierGroup(
            external_group_id="g", name="Group",
            options=[ModifierOption(external_option_id="o", name="Option")],
        )
        product.modifier_groups.append(group)
        db.add_all([connection, product])
        db.flush()

        with pytest.raises(IntegrityError):
            with db.begin_nested():
                db.add(
                    CatalogConnection(
                        integration_id=integration.id,
                        merchant_id=merchant.id,
                        store_id=store.id,
                        partner_type="other",
                        partner_schema_version="1",
                    )
                )
                db.flush()

        with pytest.raises(IntegrityError):
            with db.begin_nested():
                db.add(ProductVariant(
                    product_id=product.id, external_variant_id="v", name="Duplicate"
                ))
                db.flush()

        with pytest.raises(IntegrityError):
            with db.begin_nested():
                db.add(ModifierGroup(
                    product_id=product.id, external_group_id="g", name="Duplicate"
                ))
                db.flush()

        with pytest.raises(IntegrityError):
            with db.begin_nested():
                db.add(ModifierOption(
                    modifier_group_id=group.id, external_option_id="o", name="Duplicate"
                ))
                db.flush()
        db.commit()
    finally:
        db.rollback()
        db.close()
        if owner_id is not None:
            _delete_owner(owner_id)

def test_product_children_cascade_and_database_metadata_matches_models():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration = _create_owner_and_integration(db)
        owner_id = owner.id
        merchant = Merchant(owner_id=owner.id, external_merchant_id="m", name="Merchant")
        db.add(merchant)
        db.flush()
        store = Store(
            merchant_id=merchant.id, external_store_id="s", name="Store", currency_code="USD"
        )
        db.add(store)
        db.flush()
        product = _new_product(integration, store)
        product.variants.append(
            ProductVariant(external_variant_id="v", name="Variant")
        )
        product.modifier_groups.append(
            ModifierGroup(
                external_group_id="g", name="Group",
                options=[ModifierOption(external_option_id="o", name="Option")],
            )
        )
        db.add(product)
        db.commit()
        product_id = product.id
        db.delete(product)
        db.commit()
        assert db.scalar(
            select(func.count()).select_from(ProductVariant).where(
                ProductVariant.product_id == product_id
            )
        ) == 0
        assert db.scalar(
            select(func.count()).select_from(ModifierGroup).where(
                ModifierGroup.product_id == product_id
            )
        ) == 0

        expected_tables = {
            "merchants", "stores", "catalog_connections", "catalog_categories",
            "catalog_products", "product_variants", "modifier_groups", "modifier_options",
            "catalog_ingestion_runs", "catalog_ingestion_records",
        }
        assert expected_tables <= set(Base.metadata.tables)
        inspector = inspect(engine)
        assert expected_tables <= set(inspector.get_table_names())
        for table_name in expected_tables:
            model_columns = set(Base.metadata.tables[table_name].columns.keys())
            database_columns = {column["name"] for column in inspector.get_columns(table_name)}
            assert model_columns == database_columns
        assert {
            index["name"] for index in inspector.get_indexes("catalog_products")
        } >= {"ix_catalog_products_store_id", "ix_catalog_products_category_id"}
    finally:
        db.rollback()
        db.close()
        if owner_id is not None:
            _delete_owner(owner_id)
