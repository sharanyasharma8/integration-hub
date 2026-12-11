"""Merchant store model."""
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.core.database import Base


class Store(Base):
    __tablename__ = "stores"
    __table_args__ = (
        UniqueConstraint("merchant_id", "external_store_id", name="uq_stores_merchant_external_id"),
        UniqueConstraint("id", "merchant_id", name="uq_stores_id_merchant_id"),
        CheckConstraint("char_length(currency_code) = 3", name="ck_stores_currency_code_length"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    merchant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("merchants.id", ondelete="CASCADE"), nullable=False
    )
    external_store_id: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    merchant: Mapped["Merchant"] = relationship("Merchant", back_populates="stores")  # noqa: F821
    catalog_connections: Mapped[list["CatalogConnection"]] = relationship(  # noqa: F821
        "CatalogConnection", back_populates="store", cascade="all, delete-orphan", passive_deletes=True
    )
    catalog_products: Mapped[list["CatalogProduct"]] = relationship(  # noqa: F821
        "CatalogProduct", back_populates="store", cascade="all, delete-orphan", passive_deletes=True
    )

    def __repr__(self) -> str:
        return f"<Store id={self.id} external_store_id={self.external_store_id}>"
