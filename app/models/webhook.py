"""Webhook registration model; signing_secret stores a versioned encrypted Fernet token."""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.core.database import Base


class Webhook(Base):
    __tablename__ = "webhooks"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    integration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("integrations.id", ondelete="CASCADE"), nullable=False
    )
    target_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    event_type: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    signing_secret: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    integration: Mapped["Integration"] = relationship("Integration", back_populates="webhooks")  # noqa: F821
    deliveries: Mapped[list["WebhookDelivery"]] = relationship(  # noqa: F821
        "WebhookDelivery", back_populates="webhook", cascade="all, delete-orphan"
    )  # noqa: F821

    def __repr__(self) -> str:
        return f"<Webhook id={self.id} event_type={self.event_type} active={self.is_active}>"
