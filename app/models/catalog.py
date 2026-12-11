"""Canonical catalog entities and product configuration models."""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func, text

from app.core.database import Base


class CatalogCategory(Base):
    __tablename__ = "catalog_categories"
    __table_args__ = (
        UniqueConstraint(
            "integration_id", "external_category_id", name="uq_catalog_categories_integration_external_id"
        ),
        UniqueConstraint("id", "integration_id", name="uq_catalog_categories_id_integration_id"),
        CheckConstraint(
            "NOT is_mapped OR canonical_category_key IS NOT NULL",
            name="ck_catalog_categories_mapped_requires_key",
        ),
        Index("ix_catalog_categories_canonical_key", "canonical_category_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    integration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("integrations.id", ondelete="CASCADE"), nullable=False
    )
    external_category_id: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    canonical_category_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_mapped: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    products: Mapped[list["CatalogProduct"]] = relationship(
        "CatalogProduct",
        primaryjoin="CatalogCategory.id == CatalogProduct.category_id",
        foreign_keys="CatalogProduct.category_id",
        back_populates="category",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"<CatalogCategory id={self.id} external_category_id={self.external_category_id}>"


class CatalogProduct(Base):
    __tablename__ = "catalog_products"
    __table_args__ = (
        UniqueConstraint(
            "integration_id", "external_product_id", name="uq_catalog_products_integration_external_id"
        ),
        ForeignKeyConstraint(
            ["integration_id", "store_id"],
            ["catalog_connections.integration_id", "catalog_connections.store_id"],
            name="fk_catalog_products_connection_integration_store",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["category_id", "integration_id"],
            ["catalog_categories.id", "catalog_categories.integration_id"],
            name="fk_catalog_products_category_integration",
            deferrable=True,
            initially="DEFERRED",
        ),
        CheckConstraint("price_amount >= 0", name="ck_catalog_products_price_nonnegative"),
        CheckConstraint("char_length(currency_code) = 3", name="ck_catalog_products_currency_code_length"),
        CheckConstraint(
            "availability_status IN ('available', 'unavailable', 'in_stock', "
            "'out_of_stock', 'preorder', 'discontinued', 'unknown')",
            name="ck_catalog_products_availability_status",
        ),
        CheckConstraint("char_length(content_hash) = 64", name="ck_catalog_products_content_hash_length"),
        Index("ix_catalog_products_store_id", "store_id"),
        Index("ix_catalog_products_category_id", "category_id"),
        Index("ix_catalog_products_availability", "availability_status"),
        Index("ix_catalog_products_integration_store", "integration_id", "store_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    integration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("integrations.id", ondelete="CASCADE"), nullable=False
    )
    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("stores.id", ondelete="CASCADE"), nullable=False
    )
    external_product_id: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    price_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    availability_status: Mapped[str] = mapped_column(String(32), nullable=False)
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("catalog_categories.id", ondelete="SET NULL"),
        nullable=True,
    )
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    store: Mapped["Store"] = relationship("Store", back_populates="catalog_products")  # noqa: F821
    category: Mapped["CatalogCategory | None"] = relationship(
        "CatalogCategory",
        primaryjoin="CatalogProduct.category_id == CatalogCategory.id",
        foreign_keys=[category_id],
        back_populates="products",
    )
    variants: Mapped[list["ProductVariant"]] = relationship(
        "ProductVariant", back_populates="product", cascade="all, delete-orphan",
        passive_deletes=True,
    )
    modifier_groups: Mapped[list["ModifierGroup"]] = relationship(
        "ModifierGroup", back_populates="product", cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"<CatalogProduct id={self.id} external_product_id={self.external_product_id}>"


class ProductVariant(Base):
    __tablename__ = "product_variants"
    __table_args__ = (
        UniqueConstraint("product_id", "external_variant_id", name="uq_product_variants_product_external_id"),
        CheckConstraint(
            "price_override IS NULL OR price_override >= 0",
            name="ck_product_variants_price_override_nonnegative",
        ),
        Index("ix_product_variants_sku", "sku"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("catalog_products.id", ondelete="CASCADE"), nullable=False
    )
    external_variant_id: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    sku: Mapped[str | None] = mapped_column(String(128), nullable=True)
    price_override: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    is_available: Mapped[bool | None] = mapped_column(
        Boolean, default=None, nullable=True
    )
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    product: Mapped["CatalogProduct"] = relationship("CatalogProduct", back_populates="variants")


class ModifierGroup(Base):
    __tablename__ = "modifier_groups"
    __table_args__ = (
        UniqueConstraint("product_id", "external_group_id", name="uq_modifier_groups_product_external_id"),
        CheckConstraint("minimum_selections >= 0", name="ck_modifier_groups_minimum_nonnegative"),
        CheckConstraint("maximum_selections >= minimum_selections", name="ck_modifier_groups_selection_range"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("catalog_products.id", ondelete="CASCADE"), nullable=False
    )
    external_group_id: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    minimum_selections: Mapped[int] = mapped_column(
        default=0, server_default=text("0"), nullable=False
    )
    maximum_selections: Mapped[int] = mapped_column(
        default=1, server_default=text("1"), nullable=False
    )
    is_required: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    product: Mapped["CatalogProduct"] = relationship(
        "CatalogProduct", back_populates="modifier_groups"
    )
    options: Mapped[list["ModifierOption"]] = relationship(
        "ModifierOption", back_populates="modifier_group",
        cascade="all, delete-orphan", passive_deletes=True,
    )


class ModifierOption(Base):
    __tablename__ = "modifier_options"
    __table_args__ = (
        UniqueConstraint(
            "modifier_group_id", "external_option_id", name="uq_modifier_options_group_external_id"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    modifier_group_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("modifier_groups.id", ondelete="CASCADE"), nullable=False
    )
    external_option_id: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    price_adjustment: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), default=Decimal("0.00"), server_default=text("0"), nullable=False
    )
    is_available: Mapped[bool | None] = mapped_column(
        Boolean, default=None, nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    modifier_group: Mapped["ModifierGroup"] = relationship(
        "ModifierGroup", back_populates="options"
    )
