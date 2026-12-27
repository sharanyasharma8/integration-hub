"""
API key business logic.

Machine credentials are integration-scoped and carry explicit action scopes.
Only a hash of each raw key is persisted; authentication returns the credential
record so the caller can authorize the requested action.
"""
import uuid

from sqlalchemy.orm import Session

from app.core.permissions import SUPPORTED_API_KEY_SCOPES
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
from app.core.permissions import SUPPORTED_API_KEY_SCOPES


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

    @staticmethod
    def _validate_scopes(scopes: list[str]) -> list[str]:
        normalized = list(dict.fromkeys(scope.strip() for scope in scopes))
        if not normalized or any(not scope for scope in normalized):
            raise ValueError("At least one non-empty API key scope is required.")
        unsupported = set(normalized) - SUPPORTED_API_KEY_SCOPES
        if unsupported:
            raise ValueError(f"Unsupported API key scope(s): {', '.join(sorted(unsupported))}")
        return normalized

    def create(
        self, *, integration_id: uuid.UUID, owner_id: uuid.UUID, name: str,
        scopes: list[str] | None = None,
    ) -> tuple[APIKey, str]:
        self._get_owned_integration(integration_id, owner_id)
        effective_scopes = self._validate_scopes(
            scopes if scopes is not None else ["events:trigger"]
        )
        raw_key, key_hash, key_prefix = generate_api_key()
        api_key = self.repo.create(
            integration_id=integration_id, key_hash=key_hash, key_prefix=key_prefix,
            name=name, scopes=effective_scopes,
        )
        return api_key, raw_key

    def list_for_integration(self, *, integration_id: uuid.UUID, owner_id: uuid.UUID) -> list[APIKey]:
        self._get_owned_integration(integration_id, owner_id)
        return self.repo.list_for_integration(integration_id)

    def rotate(
        self, *, integration_id: uuid.UUID, owner_id: uuid.UUID, api_key_id: uuid.UUID
    ) -> tuple[APIKey, str]:
        self._get_owned_integration(integration_id, owner_id)
        old_key = self.repo.get_by_id_for_integration(api_key_id, integration_id)
        if old_key is None:
            raise APIKeyNotFoundError(f"API key '{api_key_id}' not found.")
        self.repo.revoke(old_key)
        raw_key, key_hash, key_prefix = generate_api_key()
        new_key = self.repo.create(
            integration_id=integration_id, key_hash=key_hash, key_prefix=key_prefix,
            name=old_key.name, scopes=list(old_key.scopes),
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

    def authenticate(self, *, raw_key: str) -> APIKey:
        key_hash = hash_token_value(raw_key)
        api_key = self.repo.get_by_hash(key_hash)
        if api_key is None or not api_key.is_active:
            raise InvalidAPIKeyError("API key is invalid or has been revoked.")
        integration = api_key.integration
        if integration is None or not integration.is_enabled:
            raise InvalidAPIKeyError("The integration for this API key is disabled.")
        self.repo.touch_last_used(api_key)
        return api_key
