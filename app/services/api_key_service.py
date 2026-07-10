"""
API Key business logic.

Note that generation itself (generate_api_key -> raw/hash/prefix) lives
in app/core/security.py alongside the rest of the crypto surface — this
service is the business-rule layer on top: enforcing that keys are
always created/rotated/deleted through an Integration the requesting
user actually owns, and touching last_used_at on successful auth.
"""

import uuid

from sqlalchemy.orm import Session

from app.core.security import generate_api_key, hash_token_value
from app.exceptions.custom_exceptions import (
    APIKeyNotFoundError,
    IntegrationNotFoundError,
    InvalidAPIKeyError,
)
from app.models.api_key import APIKey
from app.models.integration import Integration
from app.repositories.api_key_repository import APIKeyRepository
from app.repositories.integration_repository import IntegrationRepository


class APIKeyService:
    def __init__(self, db: Session):
        self.db = db
        self.repo = APIKeyRepository(db)
        self.integration_repo = IntegrationRepository(db)

    def _get_owned_integration(self, integration_id: uuid.UUID, owner_id: uuid.UUID) -> Integration:
        integration = self.integration_repo.get_by_id_for_owner(integration_id, owner_id)
        if integration is None:
            raise IntegrationNotFoundError(f"Integration '{integration_id}' not found.")
        return integration

    def create(
        self, *, integration_id: uuid.UUID, owner_id: uuid.UUID, name: str
    ) -> tuple[APIKey, str]:
        self._get_owned_integration(integration_id, owner_id)

        raw_key, key_hash, key_prefix = generate_api_key()
        api_key = self.repo.create(
            integration_id=integration_id, key_hash=key_hash, key_prefix=key_prefix, name=name
        )
        return api_key, raw_key

    def list_for_integration(self, *, integration_id: uuid.UUID, owner_id: uuid.UUID) -> list[APIKey]:
        self._get_owned_integration(integration_id, owner_id)
        return self.repo.list_for_integration(integration_id)

    def rotate(
        self, *, integration_id: uuid.UUID, owner_id: uuid.UUID, api_key_id: uuid.UUID
    ) -> tuple[APIKey, str]:
        """
        Rotation = revoke the old key, mint a brand new one. The old
        key's row is retained (revoked, not deleted) so delivery/audit
        history referencing it stays intact; a fresh row is created for
        the new secret so old and new keys never share a hash.
        """
        self._get_owned_integration(integration_id, owner_id)

        old_key = self.repo.get_by_id_for_integration(api_key_id, integration_id)
        if old_key is None:
            raise APIKeyNotFoundError(f"API key '{api_key_id}' not found.")

        self.repo.revoke(old_key)

        raw_key, key_hash, key_prefix = generate_api_key()
        new_key = self.repo.create(
            integration_id=integration_id,
            key_hash=key_hash,
            key_prefix=key_prefix,
            name=old_key.name,
        )
        return new_key, raw_key

    def delete(
        self, *, integration_id: uuid.UUID, owner_id: uuid.UUID, api_key_id: uuid.UUID
    ) -> None:
        self._get_owned_integration(integration_id, owner_id)

        api_key = self.repo.get_by_id_for_integration(api_key_id, integration_id)
        if api_key is None:
            raise APIKeyNotFoundError(f"API key '{api_key_id}' not found.")

        self.repo.delete(api_key)

    def authenticate(self, *, raw_key: str) -> Integration:
        """
        Resolves a raw API key (as presented in an X-API-Key header) to
        its owning, active Integration. Used by get_current_integration.
        """
        key_hash = hash_token_value(raw_key)
        api_key = self.repo.get_by_hash(key_hash)

        if api_key is None or not api_key.is_active:
            raise InvalidAPIKeyError("API key is invalid or has been revoked.")

        integration = api_key.integration
        if integration is None or not integration.is_enabled:
            raise InvalidAPIKeyError("The integration for this API key is disabled.")

        self.repo.touch_last_used(api_key)
        return integration
