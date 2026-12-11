"""Link a generic Integration to a merchant store catalog."""
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.core.database import Base


class CatalogConnection(Base):
    __tablename__ = "catalog_connections"
    __table_args__ = (
        UniqueConstraint("integration_id", name="uq_catalog_connections_integration_id"),
        UniqueConstraint(
            "integration_id", "store_id",
            name="uq_catalog_connections_integration_store_id",
        ),
        ForeignKeyConstraint(
            ["store_id", "merchant_id"],
            ["stores.id", "stores.merchant_id"],
            name="fk_catalog_connections_store_merchant",
            ondelete="CASCADE",
        ),
        Index("ix_catalog_connections_merchant_id", "merchant_id"),
        Index("ix_catalog_connections_store_id", "store_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    integration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("integrations.id", ondelete="CASCADE"), nullable=False
    )
    merchant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    store_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    partner_type: Mapped[str] = mapped_column(String(64), nullable=False)
    partner_schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_successful_sync_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    integration: Mapped["Integration"] = relationship("Integration")  # noqa: F821
    store: Mapped["Store"] = relationship("Store", back_populates="catalog_connections")  # noqa: F821

    def __repr__(self) -> str:
        return f"<CatalogConnection id={self.id} integration_id={self.integration_id}>"
