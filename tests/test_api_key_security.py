"""Focused tests for IntegrationHub API-key security controls."""
import uuid
from types import SimpleNamespace

import pytest

from app.core.security import hash_token_value
from app.exceptions.custom_exceptions import (
    ForbiddenError, IntegrationNotFoundError, InvalidAPIKeyError,
)
from app.schemas.api_key import APIKeyCreateRequest
from app.services import api_key_service


class MemoryAPIKeyRepository:
    def __init__(self, keys_by_hash=None):
        self.keys_by_hash = keys_by_hash or {}
        self.created_values = None
        self.touched = []
        self.keys_by_id = {}

    def get_by_id_for_integration(self, api_key_id, integration_id):
        return self.keys_by_id.get((api_key_id, integration_id))

    def revoke(self, api_key):
        api_key.is_active = False

    def get_by_hash(self, key_hash):
        return self.keys_by_hash.get(key_hash)

    def touch_last_used(self, api_key):
        self.touched.append(api_key)

    def create(self, **values):
        self.created_values = values
        return SimpleNamespace(id=uuid.uuid4(), is_active=True, **values)


class StaticIntegrationRepository:
    def __init__(self, integration=None):
        self.integration = integration
        self.lookups = []

    def get_by_id_for_owner(self, integration_id, owner_id):
        self.lookups.append((integration_id, owner_id))
        if (
            self.integration is not None
            and self.integration.id == integration_id
            and self.integration.owner_id == owner_id
        ):
            return self.integration
        return None


def install_repositories(monkeypatch, key_repository, integration_repository=None):
    monkeypatch.setattr(api_key_service, "APIKeyRepository", lambda _db: key_repository)
    if integration_repository is None:
        integration_repository = StaticIntegrationRepository()
    monkeypatch.setattr(
        api_key_service,
        "IntegrationRepository",
        lambda _db: integration_repository,
    )
    return api_key_service.APIKeyService(db=object())


def test_created_api_key_is_hashed_and_requires_integration_ownership(monkeypatch):
    owner_id = uuid.uuid4()
    integration = SimpleNamespace(id=uuid.uuid4(), owner_id=owner_id, is_enabled=True)
    key_repository = MemoryAPIKeyRepository()
    integration_repository = StaticIntegrationRepository(integration)
    service = install_repositories(monkeypatch, key_repository, integration_repository)

    api_key, raw_key = service.create(
        integration_id=integration.id,
        owner_id=owner_id,
        name="automation",
    )

    assert key_repository.created_values["key_hash"] == hash_token_value(raw_key)
    assert key_repository.created_values["key_hash"] != raw_key
    assert key_repository.created_values["key_prefix"]
    assert key_repository.created_values["scopes"] == ["events:trigger"]
    assert "raw_key" not in key_repository.created_values
    assert api_key.key_hash == hash_token_value(raw_key)
    assert integration_repository.lookups == [(integration.id, owner_id)]


def test_api_key_creation_rejects_an_integration_not_owned_by_caller(monkeypatch):
    owner_id = uuid.uuid4()
    integration = SimpleNamespace(
        id=uuid.uuid4(), owner_id=uuid.uuid4(), is_enabled=True
    )
    key_repository = MemoryAPIKeyRepository()
    integration_repository = StaticIntegrationRepository(integration)
    service = install_repositories(monkeypatch, key_repository, integration_repository)

    with pytest.raises(IntegrationNotFoundError):
        service.create(
            integration_id=integration.id,
            owner_id=owner_id,
            name="unauthorised",
        )

    assert key_repository.created_values is None


def test_api_key_creation_rejects_unsupported_scope(monkeypatch):
    owner_id = uuid.uuid4()
    integration = SimpleNamespace(id=uuid.uuid4(), owner_id=owner_id, is_enabled=True)
    key_repository = MemoryAPIKeyRepository()
    service = install_repositories(
        monkeypatch, key_repository, StaticIntegrationRepository(integration)
    )

    with pytest.raises(ValueError, match="Unsupported API key scope"):
        service.create(
            integration_id=integration.id, owner_id=owner_id,
            name="invalid", scopes=["admin:*"],
        )

    assert key_repository.created_values is None


def test_api_key_request_schema_rejects_unknown_scopes():
    with pytest.raises(ValueError, match="Unsupported API key scope"):
        APIKeyCreateRequest(scopes=["events:trigger", "users:delete"])


def test_api_key_request_schema_deduplicates_and_normalizes_scopes():
    request = APIKeyCreateRequest(scopes=[" events:trigger ", "events:trigger"])
    assert request.scopes == ["events:trigger"]


def test_key_rotation_preserves_the_original_scope_set(monkeypatch):
    owner_id = uuid.uuid4()
    integration = SimpleNamespace(id=uuid.uuid4(), owner_id=owner_id, is_enabled=True)
    old_key_id = uuid.uuid4()
    old_key = SimpleNamespace(
        id=old_key_id, name="event-publisher",
        scopes=["events:trigger"], is_active=True,
    )
    key_repository = MemoryAPIKeyRepository()
    key_repository.keys_by_id[(old_key_id, integration.id)] = old_key
    service = install_repositories(
        monkeypatch, key_repository, StaticIntegrationRepository(integration)
    )

    new_key, raw_key = service.rotate(
        integration_id=integration.id, owner_id=owner_id, api_key_id=old_key_id
    )

    assert old_key.is_active is False
    assert new_key.scopes == ["events:trigger"]
    assert key_repository.created_values["scopes"] == ["events:trigger"]
    assert key_repository.created_values["key_hash"] == hash_token_value(raw_key)


def test_valid_api_keys_resolve_only_to_their_bound_integration_and_scopes(monkeypatch):
    integration_a = SimpleNamespace(id=uuid.uuid4(), is_enabled=True)
    integration_b = SimpleNamespace(id=uuid.uuid4(), is_enabled=True)
    raw_key_a = "ihub_test_key_for_integration_a"
    raw_key_b = "ihub_test_key_for_integration_b"
    key_a = SimpleNamespace(is_active=True, integration=integration_a, scopes=["events:trigger"])
    key_b = SimpleNamespace(is_active=True, integration=integration_b, scopes=[])
    key_repository = MemoryAPIKeyRepository(
        {
            hash_token_value(raw_key_a): key_a,
            hash_token_value(raw_key_b): key_b,
        }
    )
    service = install_repositories(monkeypatch, key_repository)

    assert service.authenticate(raw_key=raw_key_a) is key_a
    assert service.authenticate(raw_key=raw_key_b) is key_b
    assert key_repository.touched == [key_a, key_b]
    assert key_a.scopes == ["events:trigger"]

    with pytest.raises(InvalidAPIKeyError):
        service.authenticate(raw_key=f"{raw_key_a}-modified")


def test_revoked_api_key_is_rejected_without_touching_last_used(monkeypatch):
    integration = SimpleNamespace(id=uuid.uuid4(), is_enabled=True)
    raw_key = "ihub_revoked_key"
    revoked_key = SimpleNamespace(is_active=False, integration=integration, scopes=[])
    key_repository = MemoryAPIKeyRepository(
        {hash_token_value(raw_key): revoked_key}
    )
    service = install_repositories(monkeypatch, key_repository)

    with pytest.raises(InvalidAPIKeyError):
        service.authenticate(raw_key=raw_key)

    assert key_repository.touched == []


def test_api_key_for_disabled_integration_is_rejected(monkeypatch):
    disabled_integration = SimpleNamespace(id=uuid.uuid4(), is_enabled=False)
    raw_key = "ihub_key_for_disabled_integration"
    active_key = SimpleNamespace(is_active=True, integration=disabled_integration, scopes=[])
    key_repository = MemoryAPIKeyRepository(
        {hash_token_value(raw_key): active_key}
    )
    service = install_repositories(monkeypatch, key_repository)

    with pytest.raises(InvalidAPIKeyError):
        service.authenticate(raw_key=raw_key)

    assert key_repository.touched == []


def test_authenticated_integration_denies_missing_scope():
    from app.core.deps import AuthenticatedIntegration

    principal = AuthenticatedIntegration(
        integration=SimpleNamespace(id=uuid.uuid4()),
        scopes=frozenset(),
    )
    with pytest.raises(ForbiddenError):
        principal.require_scope("events:trigger")


def test_authenticated_integration_allows_granted_scope():
    from app.core.deps import AuthenticatedIntegration

    principal = AuthenticatedIntegration(
        integration=SimpleNamespace(id=uuid.uuid4()),
        scopes=frozenset({"events:trigger"}),
    )
    principal.require_scope("events:trigger")
