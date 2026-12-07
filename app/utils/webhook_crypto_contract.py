"""Cross-language AES-256-GCM envelope contract for webhook signing secrets."""
import base64
import os
import re
import uuid
from collections.abc import Mapping

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_PREFIX = "ihub-aes256gcm"
_VERSION = "v1"
_NONCE_BYTES = 12
_KEY_BYTES = 32
_TAG_BYTES = 16
_KEY_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def decode_aes256_key(encoded_key: str) -> bytes:
    """Decode a Base64 AES-256 key and validate its size."""
    try:
        key = base64.b64decode(encoded_key, altchars=b"-_", validate=True)
    except (ValueError, TypeError) as exc:
        raise ValueError("AES-GCM key must be valid Base64.") from exc
    if len(key) != _KEY_BYTES:
        raise ValueError("AES-GCM key material must be exactly 32 bytes.")
    return key


def parse_aes256_keyring(serialized: str | None) -> dict[str, bytes]:
    """Parse the Java-compatible semicolon-separated key-id/Base64 keyring."""
    if serialized is None or not serialized.strip():
        return {}
    result: dict[str, bytes] = {}
    for entry in serialized.split(";"):
        key_id, separator, encoded_key = entry.strip().partition("=")
        if not separator or not key_id or not encoded_key:
            raise ValueError(
                "WEBHOOK_AES256_GCM_KEYS must use key-id=base64 pairs separated by semicolons."
            )
        if not _KEY_ID_PATTERN.fullmatch(key_id):
            raise ValueError("AES-GCM key identifier must be 1-64 URL-safe characters.")
        if key_id in result:
            raise ValueError(f"Duplicate AES-GCM key identifier: {key_id}.")
        result[key_id] = decode_aes256_key(encoded_key)
    return result


def build_associated_data(webhook_id: uuid.UUID | str) -> bytes:
    """Return the exact UTF-8 AAD shared with the Java implementation."""
    canonical_id = str(uuid.UUID(str(webhook_id)))
    return f"integrationhub:webhook-signing-secret:v1:{canonical_id}".encode("utf-8")


def _encode_urlsafe(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _decode_urlsafe(value: str) -> bytes:
    if not value or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("AES-GCM envelope contains invalid Base64URL data.")
    padded = value + ("=" * (-len(value) % 4))
    try:
        return base64.b64decode(padded, altchars=b"-_", validate=True)
    except (ValueError, TypeError) as exc:
        raise ValueError("AES-GCM envelope contains invalid Base64URL data.") from exc


def _validate_key_id(key_id: str) -> None:
    if not isinstance(key_id, str) or not _KEY_ID_PATTERN.fullmatch(key_id):
        raise ValueError("AES-GCM key identifier must be 1-64 URL-safe characters.")


def encrypt_secret(
    plaintext: str,
    *,
    webhook_id: uuid.UUID | str,
    key_id: str,
    key: bytes,
) -> str:
    """Encrypt with a fresh 96-bit nonce and return the versioned envelope."""
    if not isinstance(plaintext, str):
        raise TypeError("Webhook signing secret must be a string.")
    _validate_key_id(key_id)
    if not isinstance(key, bytes) or len(key) != _KEY_BYTES:
        raise ValueError("AES-GCM key material must be exactly 32 bytes.")

    nonce = os.urandom(_NONCE_BYTES)
    ciphertext_and_tag = AESGCM(key).encrypt(
        nonce, plaintext.encode("utf-8"), build_associated_data(webhook_id)
    )
    return ":".join((
        _PREFIX, _VERSION, key_id, _encode_urlsafe(nonce),
        _encode_urlsafe(ciphertext_and_tag),
    ))


def decrypt_secret(
    envelope: str,
    *,
    webhook_id: uuid.UUID | str,
    keys: Mapping[str, bytes],
) -> str:
    """Decrypt an AES-GCM envelope; malformed values and unknown keys fail closed."""
    if not isinstance(envelope, str):
        raise TypeError("Encrypted webhook secret must be a string.")
    parts = envelope.split(":")
    if len(parts) != 5 or parts[0] != _PREFIX or parts[1] != _VERSION:
        raise ValueError("Unsupported or malformed webhook secret envelope.")

    key_id = parts[2]
    _validate_key_id(key_id)
    key = keys.get(key_id)
    if key is None:
        raise ValueError(f"No AES-GCM key is configured for key ID '{key_id}'.")
    if not isinstance(key, bytes) or len(key) != _KEY_BYTES:
        raise ValueError("AES-GCM key material must be exactly 32 bytes.")

    nonce = _decode_urlsafe(parts[3])
    ciphertext_and_tag = _decode_urlsafe(parts[4])
    if len(nonce) != _NONCE_BYTES:
        raise ValueError("AES-GCM nonce must be exactly 12 bytes.")
    if len(ciphertext_and_tag) < _TAG_BYTES:
        raise ValueError("AES-GCM ciphertext is missing its authentication tag.")

    plaintext = AESGCM(key).decrypt(
        nonce, ciphertext_and_tag, build_associated_data(webhook_id)
    )
    return plaintext.decode("utf-8")
