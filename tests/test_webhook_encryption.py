from cryptography.fernet import Fernet

from app.core.config import settings
from app.utils.webhook_secrets import decrypt_signing_secret, encrypt_signing_secret, rotate_encrypted_secret


def test_signing_secret_is_encrypted_at_rest(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "WEBHOOK_ENCRYPTION_KEY", key)
    monkeypatch.setattr(settings, "WEBHOOK_ENCRYPTION_KEY_PREVIOUS", [])
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")

    encrypted = encrypt_signing_secret("once-only-secret")

    assert encrypted.startswith("ihub-fernet:v1:")
    assert "once-only-secret" not in encrypted
    assert decrypt_signing_secret(encrypted) == "once-only-secret"


def test_rotation_accepts_previous_key_and_reencrypts_with_active_key(monkeypatch):
    old_key = Fernet.generate_key().decode()
    new_key = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "WEBHOOK_ENCRYPTION_KEY", old_key)
    monkeypatch.setattr(settings, "WEBHOOK_ENCRYPTION_KEY_PREVIOUS", [])
    encrypted_with_old = encrypt_signing_secret("rotate-me")

    monkeypatch.setattr(settings, "WEBHOOK_ENCRYPTION_KEY", new_key)
    monkeypatch.setattr(settings, "WEBHOOK_ENCRYPTION_KEY_PREVIOUS", [old_key])
    rotated = rotate_encrypted_secret(encrypted_with_old)

    assert rotated != encrypted_with_old
    assert decrypt_signing_secret(rotated) == "rotate-me"
    assert Fernet(new_key.encode()).decrypt(rotated.removeprefix("ihub-fernet:v1:").encode()).decode() == "rotate-me"


def test_plaintext_legacy_secret_is_rejected_in_production(monkeypatch):
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    try:
        import pytest
        from cryptography.fernet import InvalidToken
        with pytest.raises(InvalidToken):
            decrypt_signing_secret("legacy-plaintext")
    finally:
        monkeypatch.setattr(settings, "ENVIRONMENT", "development")
