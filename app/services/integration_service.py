"""
Integration business logic.

Demonstrates the caching pattern used throughout this platform:
single-resource GETs are cached in Redis keyed by resource id, and
every write path (update, enable/disable, delete) explicitly
invalidates that key. This is the standard, defensible cache
invalidation strategy for a resource with low write frequency and
high read frequency relative to writes.
"""

import uuid

from sqlalchemy.orm import Session

from app.core.redis_client import cache_delete, cache_get, cache_set
from app.exceptions.custom_exceptions import IntegrationNotFoundError
from app.models.integration import Integration
from app.repositories.integration_repository import IntegrationRepository
from app.schemas.integration import IntegrationResponse

_CACHE_KEY_PREFIX = "integration"


def _cache_key(integration_id: uuid.UUID) -> str:
    return f"{_CACHE_KEY_PREFIX}:{integration_id}"


class IntegrationService:
    def __init__(self, db: Session):
        self.db = db
        self.repo = IntegrationRepository(db)

    def create(self, *, owner_id: uuid.UUID, name: str, description: str | None) -> Integration:
        return self.repo.create(owner_id=owner_id, name=name, description=description)

    def list_for_owner(
        self, *, owner_id: uuid.UUID, limit: int, offset: int
    ) -> tuple[list[Integration], int]:
        return self.repo.list_for_owner(owner_id, limit=limit, offset=offset)

    def get(self, *, integration_id: uuid.UUID, owner_id: uuid.UUID) -> IntegrationResponse:
        """
        Returns an IntegrationResponse (not the ORM model) because a
        cache hit yields a plain dict, not a live SQLAlchemy instance.
        Reconstructing a fake ORM object from cached JSON would risk
        type mismatches (e.g. datetimes deserializing as strings) —
        validating straight into the response schema avoids that
        entirely and is exactly what the response schema exists for.
        """
        cached = cache_get(_cache_key(integration_id))
        if cached is not None:
            # Cache hit still re-validates ownership against the cached
            # payload before trusting it — the cache must never become
            # an authorization bypass.
            if cached.get("owner_id") == str(owner_id):
                return IntegrationResponse.model_validate(cached)

        integration = self.repo.get_by_id_for_owner(integration_id, owner_id)
        if integration is None:
            raise IntegrationNotFoundError(f"Integration '{integration_id}' not found.")

        response = IntegrationResponse.model_validate(integration)
        cache_set(_cache_key(integration_id), response.model_dump(mode="json"))
        return response

    def update(
        self,
        *,
        integration_id: uuid.UUID,
        owner_id: uuid.UUID,
        name: str | None,
        description: str | None,
    ) -> Integration:
        integration = self.repo.get_by_id_for_owner(integration_id, owner_id)
        if integration is None:
            raise IntegrationNotFoundError(f"Integration '{integration_id}' not found.")

        updated = self.repo.update(integration, name=name, description=description)
        cache_delete(_cache_key(integration_id))
        return updated

    def set_enabled(
        self, *, integration_id: uuid.UUID, owner_id: uuid.UUID, is_enabled: bool
    ) -> Integration:
        integration = self.repo.get_by_id_for_owner(integration_id, owner_id)
        if integration is None:
            raise IntegrationNotFoundError(f"Integration '{integration_id}' not found.")

        updated = self.repo.set_enabled(integration, is_enabled=is_enabled)
        cache_delete(_cache_key(integration_id))
        return updated

    def delete(self, *, integration_id: uuid.UUID, owner_id: uuid.UUID) -> None:
        integration = self.repo.get_by_id_for_owner(integration_id, owner_id)
        if integration is None:
            raise IntegrationNotFoundError(f"Integration '{integration_id}' not found.")

        self.repo.delete(integration)
        cache_delete(_cache_key(integration_id))
