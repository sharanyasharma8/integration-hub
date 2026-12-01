"""
HMAC signing for outbound webhook payloads.

The exact canonical JSON bytes used for the signature are also sent as the
HTTP request body. This avoids signatures being invalidated by JSON key order
or serializer whitespace differences.
"""

import hashlib
import hmac
import json
from typing import Any


def serialize_payload(payload: dict[str, Any]) -> bytes:
    """Serialize a webhook payload deterministically for signing and delivery."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_payload(payload: dict[str, Any], secret: str) -> str:
    """Return the hex HMAC-SHA256 signature for the canonical JSON body."""
    return hmac.new(secret.encode("utf-8"), serialize_payload(payload), hashlib.sha256).hexdigest()


def verify_signature(payload: dict[str, Any], secret: str, signature: str) -> bool:
    """Compare a recomputed signature in constant time."""
    expected = sign_payload(payload, secret)
    return hmac.compare_digest(expected, signature)
