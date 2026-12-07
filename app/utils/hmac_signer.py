"""
HMAC signing for outbound webhook payloads.

The canonical UTF-8 request body is persisted at event ingestion. Workers sign
those exact bytes and send the same bytes, so another implementation language
does not need to reproduce Python JSON serialization.
"""
import hashlib
import hmac
import json
from typing import Any

PAYLOAD_FORMAT_VERSION = 1
LEGACY_DB_PAYLOAD_FORMAT_VERSION = 2
SUPPORTED_PAYLOAD_FORMAT_VERSIONS = frozenset({PAYLOAD_FORMAT_VERSION, LEGACY_DB_PAYLOAD_FORMAT_VERSION})


def serialize_payload(payload: dict[str, Any]) -> bytes:
    """Serialize a payload using the version-1 IntegrationHub JSON contract."""
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")


def sign_body(body: bytes, secret: str) -> str:
    """Return lowercase hexadecimal HMAC-SHA256 over the exact request bytes."""
    if not isinstance(body, bytes):
        raise TypeError("Webhook signing requires immutable request bytes.")
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def sign_payload(payload: dict[str, Any], secret: str) -> str:
    """Compatibility helper for callers that sign a Python payload directly."""
    return sign_body(serialize_payload(payload), secret)


def verify_signature(payload: dict[str, Any], secret: str, signature: str) -> bool:
    """Compare a recomputed payload signature in constant time."""
    expected = sign_payload(payload, secret)
    return hmac.compare_digest(expected, signature)


def verify_body_signature(body: bytes, secret: str, signature: str) -> bool:
    """Compare a signature over already-canonicalized request bytes."""
    expected = sign_body(body, secret)
    return hmac.compare_digest(expected, signature)
