"""
Data access layer for the APIKey entity.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.api_key import APIKey


class APIKeyRepository:
    def __init__(self, db: Session):
        self.db = db

    def get_by_id_for_integration(
        self, api_key_id: uuid.UUID, integration_id: uuid.UUID
    ) -> APIKey | None:
        stmt = select(APIKey).where(
            APIKey.id == api_key_id, APIKey.integration_id == integration_id
        )
        return self.db.execute(stmt).scalar_one_or_none()

    def get_by_hash(self, key_hash: str) -> APIKey | None:
        """
        Used exclusively by the authentication path (get_current_integration)
        to resolve a raw API key presented on an incoming request to its
        owning Integration.
        """
        stmt = select(APIKey).where(APIKey.key_hash == key_hash)
        return self.db.execute(stmt).scalar_one_or_none()

    def list_for_integration(self, integration_id: uuid.UUID) -> list[APIKey]:
        stmt = (
            select(APIKey)
            .where(APIKey.integration_id == integration_id)
            .order_by(APIKey.created_at.desc())
        )
        return list(self.db.execute(stmt).scalars().all())

    def create(
        self, *, integration_id: uuid.UUID, key_hash: str, key_prefix: str, name: str
    ) -> APIKey:
        api_key = APIKey(
            integration_id=integration_id, key_hash=key_hash, key_prefix=key_prefix, name=name
        )
        self.db.add(api_key)
        self.db.commit()
        self.db.refresh(api_key)
        return api_key

    def revoke(self, api_key: APIKey) -> None:
        api_key.is_active = False
        api_key.revoked_at = datetime.now(timezone.utc)
        self.db.add(api_key)
        self.db.commit()

    def delete(self, api_key: APIKey) -> None:
        self.db.delete(api_key)
        self.db.commit()

    def touch_last_used(self, api_key: APIKey) -> None:
        api_key.last_used_at = datetime.now(timezone.utc)
        self.db.add(api_key)
        self.db.commit()
