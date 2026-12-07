"""Versioned webhook-secret encryption with Fernet/AES-GCM dual reads."""
from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.config import settings
from app.utils.webhook_crypto_contract import (
    decrypt_secret,
    encrypt_secret,
    parse_aes256_keyring,
)

_FERNET_PREFIX = "ihub-fernet:v1:"
_AES_GCM_PREFIX = "ihub-aes256gcm:v1:"


def _fernet_cipher() -> MultiFernet:
    keys = [settings.WEBHOOK_ENCRYPTION_KEY, *settings.WEBHOOK_ENCRYPTION_KEY_PREVIOUS]
    keys = [key for key in keys if key]
    if not keys:
        raise RuntimeError("WEBHOOK_ENCRYPTION_KEY is required to read Fernet webhook secrets.")
    try:
        return MultiFernet([Fernet(key.encode("ascii")) for key in keys])
    except (ValueError, TypeError, UnicodeEncodeError) as exc:
        raise RuntimeError("Webhook Fernet keys must be valid.") from exc


def _aes_gcm_keyring() -> dict[str, bytes]:
    try:
        return parse_aes256_keyring(settings.WEBHOOK_AES256_GCM_KEYS)
    except ValueError as exc:
        raise RuntimeError("WEBHOOK_AES256_GCM_KEYS is invalid.") from exc


def encrypt_signing_secret(
    secret: str,
    *,
    webhook_id: str,
    encryption_format: str | None = None,
) -> str:
    """Encrypt a new secret using the explicitly configured write format."""
    selected_format = (
        encryption_format or settings.WEBHOOK_SECRET_ENCRYPTION_FORMAT
    ).lower()
    if selected_format == "fernet":
        token = _fernet_cipher().encrypt(secret.encode("utf-8")).decode("ascii")
        return _FERNET_PREFIX + token
    if selected_format == "aes256gcm":
        key_id = settings.WEBHOOK_AES256_GCM_ACTIVE_KEY_ID
        key = _aes_gcm_keyring().get(key_id)
        if not key_id or key is None:
            raise RuntimeError(
                "The active AES-GCM key ID must exist in WEBHOOK_AES256_GCM_KEYS."
            )
        return encrypt_secret(
            secret, webhook_id=webhook_id, key_id=key_id, key=key
        )
    raise RuntimeError("WEBHOOK_SECRET_ENCRYPTION_FORMAT must be fernet or aes256gcm.")


def decrypt_signing_secret(
    stored_value: str,
    *,
    webhook_id: str | None = None,
) -> str:
    """Read both authenticated envelope versions; plaintext is development-only."""
    if not isinstance(stored_value, str) or not stored_value:
        raise InvalidToken

    if stored_value.startswith(_FERNET_PREFIX):
        token = stored_value[len(_FERNET_PREFIX):].encode("ascii")
        return _fernet_cipher().decrypt(token).decode("utf-8")

    if stored_value.startswith(_AES_GCM_PREFIX):
        if webhook_id is None:
            raise InvalidToken
        try:
            return decrypt_secret(
                stored_value,
                webhook_id=webhook_id,
                keys=_aes_gcm_keyring(),
            )
        except (InvalidTag, ValueError, TypeError, UnicodeDecodeError) as exc:
            raise InvalidToken from exc

    if stored_value.startswith("ihub-") or settings.is_production:
        raise InvalidToken("Refusing an unknown or unencrypted webhook secret.")
    return stored_value


def rotate_encrypted_secret(
    stored_value: str,
    *,
    webhook_id: str,
) -> str:
    """Re-encrypt a value with the configured active write key and verify it."""
    plaintext = decrypt_signing_secret(stored_value, webhook_id=webhook_id)
    rotated = encrypt_signing_secret(plaintext, webhook_id=webhook_id)
    if decrypt_signing_secret(rotated, webhook_id=webhook_id) != plaintext:
        raise RuntimeError("Webhook signing secret failed post-encryption verification.")
    return rotated
