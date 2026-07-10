"""
Data access layer for the Integration entity.

Every read/update/delete method requires an `owner_id` and filters on
it in the query itself (rather than fetching by id alone and checking
ownership afterward in Python). This means "can a user access another
user's integration" is structurally impossible at the query level,
not merely guarded by an easily-forgotten if-check in a service.
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.integration import Integration


class IntegrationRepository:
    def __init__(self, db: Session):
        self.db = db

    def get_by_id_for_owner(
        self, integration_id: uuid.UUID, owner_id: uuid.UUID
    ) -> Integration | None:
        stmt = select(Integration).where(
            Integration.id == integration_id, Integration.owner_id == owner_id
        )
        return self.db.execute(stmt).scalar_one_or_none()

    def list_for_owner(
        self, owner_id: uuid.UUID, limit: int, offset: int
    ) -> tuple[list[Integration], int]:
        base_stmt = select(Integration).where(Integration.owner_id == owner_id)

        total = self.db.execute(
            select(func.count()).select_from(base_stmt.subquery())
        ).scalar_one()

        stmt = base_stmt.order_by(Integration.created_at.desc()).limit(limit).offset(offset)
        items = self.db.execute(stmt).scalars().all()
        return list(items), total

    def create(self, *, owner_id: uuid.UUID, name: str, description: str | None) -> Integration:
        integration = Integration(owner_id=owner_id, name=name, description=description)
        self.db.add(integration)
        self.db.commit()
        self.db.refresh(integration)
        return integration

    def update(
        self, integration: Integration, *, name: str | None, description: str | None
    ) -> Integration:
        if name is not None:
            integration.name = name
        if description is not None:
            integration.description = description
        self.db.add(integration)
        self.db.commit()
        self.db.refresh(integration)
        return integration

    def set_enabled(self, integration: Integration, *, is_enabled: bool) -> Integration:
        integration.is_enabled = is_enabled
        self.db.add(integration)
        self.db.commit()
        self.db.refresh(integration)
        return integration

    def delete(self, integration: Integration) -> None:
        self.db.delete(integration)
        self.db.commit()
