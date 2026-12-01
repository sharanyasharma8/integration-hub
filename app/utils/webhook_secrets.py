"""Versioned Fernet encryption for webhook signing secrets at rest."""
from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.config import settings

_PREFIX = "ihub-fernet:v1:"


def _cipher() -> MultiFernet:
    keys = [settings.WEBHOOK_ENCRYPTION_KEY, *settings.WEBHOOK_ENCRYPTION_KEY_PREVIOUS]
    keys = [key for key in keys if key]
    if not keys:
        raise RuntimeError("WEBHOOK_ENCRYPTION_KEY is required to encrypt webhook secrets.")
    try:
        return MultiFernet([Fernet(key.encode("ascii")) for key in keys])
    except (ValueError, TypeError) as exc:
        raise RuntimeError("Webhook encryption keys must be valid Fernet keys.") from exc


def encrypt_signing_secret(secret: str) -> str:
    """Encrypt a newly generated plaintext signing secret before persistence."""
    token = _cipher().encrypt(secret.encode("utf-8")).decode("ascii")
    return _PREFIX + token


def decrypt_signing_secret(stored_value: str) -> str:
    """Decrypt versioned values; allow plaintext only outside production for rollout safety."""
    if not stored_value.startswith(_PREFIX):
        if settings.is_production:
            raise InvalidToken("Refusing to use an unencrypted webhook secret in production.")
        return stored_value
    token = stored_value[len(_PREFIX):].encode("ascii")
    return _cipher().decrypt(token).decode("utf-8")


def rotate_encrypted_secret(stored_value: str) -> str:
    """Re-encrypt using the active key while accepting configured previous keys."""
    if not stored_value.startswith(_PREFIX):
        return encrypt_signing_secret(stored_value)
    token = stored_value[len(_PREFIX):].encode("ascii")
    rotated = _cipher().rotate(token).decode("ascii")
    return _PREFIX + rotated
