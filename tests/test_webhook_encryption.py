import base64
import uuid

import pytest
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings
from app.services import webhook_service
from app.utils.webhook_crypto_contract import parse_aes256_keyring
from app.utils.webhook_secrets import (
    decrypt_signing_secret,
    encrypt_signing_secret,
    rotate_encrypted_secret,
)


def configure_fernet(monkeypatch, *, active=None, previous=None):
    monkeypatch.setattr(settings, "WEBHOOK_ENCRYPTION_KEY", active or Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "WEBHOOK_ENCRYPTION_KEY_PREVIOUS", previous or [])
    monkeypatch.setattr(settings, "WEBHOOK_SECRET_ENCRYPTION_FORMAT", "fernet")
    monkeypatch.setattr(settings, "WEBHOOK_AES256_GCM_ACTIVE_KEY_ID", "")
    monkeypatch.setattr(settings, "WEBHOOK_AES256_GCM_KEYS", "")


def configure_aes(monkeypatch, *, active_id="active", keys=None):
    key_map = keys or {active_id: b"A" * 32}
    serialized = ";".join(
        f"{key_id}={base64.b64encode(key).decode('ascii')}"
        for key_id, key in key_map.items()
    )
    monkeypatch.setattr(settings, "WEBHOOK_AES256_GCM_KEYS", serialized)
    monkeypatch.setattr(settings, "WEBHOOK_AES256_GCM_ACTIVE_KEY_ID", active_id)
    monkeypatch.setattr(settings, "WEBHOOK_SECRET_ENCRYPTION_FORMAT", "aes256gcm")
    return key_map


def test_signing_secret_is_encrypted_at_rest_with_fernet(monkeypatch):
    configure_fernet(monkeypatch)
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    webhook_id = str(uuid.uuid4())

    encrypted = encrypt_signing_secret("once-only-secret", webhook_id=webhook_id)

    assert encrypted.startswith("ihub-fernet:v1:")
    assert "once-only-secret" not in encrypted
    assert decrypt_signing_secret(encrypted, webhook_id=webhook_id) == "once-only-secret"


def test_rotation_accepts_previous_fernet_key_and_reencrypts_with_active_key(monkeypatch):
    old_key = Fernet.generate_key().decode()
    new_key = Fernet.generate_key().decode()
    configure_fernet(monkeypatch, active=old_key)
    webhook_id = str(uuid.uuid4())
    encrypted_with_old = encrypt_signing_secret("rotate-me", webhook_id=webhook_id)

    configure_fernet(monkeypatch, active=new_key, previous=[old_key])
    rotated = rotate_encrypted_secret(encrypted_with_old, webhook_id=webhook_id)

    assert rotated != encrypted_with_old
    assert decrypt_signing_secret(rotated, webhook_id=webhook_id) == "rotate-me"
    assert Fernet(new_key.encode()).decrypt(
        rotated.removeprefix("ihub-fernet:v1:").encode()
    ).decode() == "rotate-me"


def test_aes_gcm_encrypts_and_dual_reads_with_webhook_bound_aad(monkeypatch):
    configure_fernet(monkeypatch)
    configure_aes(monkeypatch)
    webhook_id = str(uuid.uuid4())

    encrypted = encrypt_signing_secret("aes-secret", webhook_id=webhook_id)

    assert encrypted.startswith("ihub-aes256gcm:v1:active:")
    assert decrypt_signing_secret(encrypted, webhook_id=webhook_id) == "aes-secret"
    with pytest.raises(InvalidToken):
        decrypt_signing_secret(encrypted, webhook_id=str(uuid.uuid4()))

    parts = encrypted.split(":")
    parts[-1] = ("A" if parts[-1][0] != "A" else "B") + parts[-1][1:]
    with pytest.raises(InvalidToken):
        decrypt_signing_secret(":".join(parts), webhook_id=webhook_id)


def test_aes_writer_keeps_legacy_fernet_read_compatibility(monkeypatch):
    old_fernet_key = Fernet.generate_key().decode()
    configure_fernet(monkeypatch, active=old_fernet_key)
    webhook_id = str(uuid.uuid4())
    old_value = encrypt_signing_secret("legacy-secret", webhook_id=webhook_id)

    configure_aes(monkeypatch)
    monkeypatch.setattr(settings, "WEBHOOK_ENCRYPTION_KEY", old_fernet_key)

    assert decrypt_signing_secret(old_value, webhook_id=webhook_id) == "legacy-secret"


def test_aes_key_rotation_reencrypts_with_new_key_id(monkeypatch):
    configure_fernet(monkeypatch)
    old_key = b"O" * 32
    new_key = b"N" * 32
    configure_aes(monkeypatch, active_id="old", keys={"old": old_key})
    webhook_id = str(uuid.uuid4())
    existing = encrypt_signing_secret("rotate-aes", webhook_id=webhook_id)

    configure_aes(monkeypatch, active_id="new", keys={"new": new_key, "old": old_key})
    rotated = rotate_encrypted_secret(existing, webhook_id=webhook_id)

    assert rotated.split(":")[2] == "new"
    assert decrypt_signing_secret(rotated, webhook_id=webhook_id) == "rotate-aes"
    assert parse_aes256_keyring(settings.WEBHOOK_AES256_GCM_KEYS)["old"] == old_key


def test_unknown_or_malformed_encryption_envelopes_fail_closed_in_development(monkeypatch):
    configure_fernet(monkeypatch)
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")

    with pytest.raises(InvalidToken):
        decrypt_signing_secret("ihub-aes256gcm:v2:unknown", webhook_id=str(uuid.uuid4()))
    with pytest.raises(InvalidToken):
        decrypt_signing_secret("ihub-unrecognised:v1:opaque", webhook_id=str(uuid.uuid4()))


def test_plaintext_legacy_secret_is_rejected_in_production(monkeypatch):
    configure_fernet(monkeypatch)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")

    with pytest.raises(InvalidToken):
        decrypt_signing_secret("legacy-plaintext", webhook_id=str(uuid.uuid4()))


def test_webhook_creation_encrypts_using_the_persisted_webhook_id(monkeypatch):
    configure_fernet(monkeypatch)
    configure_aes(monkeypatch)
    integration = type("IntegrationStub", (), {"id": uuid.uuid4()})()
    captured = {}

    class IntegrationRepositoryStub:
        def get_by_id_for_owner(self, integration_id, owner_id):
            assert integration_id == integration.id
            return integration

    class WebhookRepositoryStub:
        def create(self, **values):
            captured.update(values)
            return type("WebhookStub", (), {"id": values["webhook_id"]})()

    class DeliveryRepositoryStub:
        pass

    monkeypatch.setattr(webhook_service, "IntegrationRepository", lambda _db: IntegrationRepositoryStub())
    monkeypatch.setattr(webhook_service, "WebhookRepository", lambda _db: WebhookRepositoryStub())
    monkeypatch.setattr(webhook_service, "WebhookDeliveryRepository", lambda _db: DeliveryRepositoryStub())

    service = webhook_service.WebhookService(db=object())
    webhook, raw_secret = service.create(
        integration_id=integration.id,
        owner_id=uuid.uuid4(),
        target_url="https://receiver.example/webhook",
        event_type="invoice.paid",
    )

    assert webhook.id == captured["webhook_id"]
    assert captured["signing_secret"].startswith("ihub-aes256gcm:v1:")
    assert decrypt_signing_secret(
        captured["signing_secret"], webhook_id=str(webhook.id)
    ) == raw_secret
