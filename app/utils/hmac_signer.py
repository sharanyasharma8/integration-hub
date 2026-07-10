"""
HMAC signing for outbound webhook payloads.

Every webhook delivery is signed with the target webhook's own
per-webhook signing_secret, using the same scheme GitHub/Stripe use:
an HMAC-SHA256 hex digest of the raw JSON body, sent in a header
(X-IntegrationHub-Signature). This lets the receiving server verify a
payload genuinely originated from IntegrationHub and was not tampered
with or forged, without needing any shared network trust.
"""

import hashlib
import hmac
import json
from typing import Any


def sign_payload(payload: dict[str, Any], secret: str) -> str:
    """
    Returns a hex-encoded HMAC-SHA256 signature of the JSON-serialized
    payload. The serialization must be deterministic (sort_keys=True)
    so the sender and receiver compute the signature over identical
    bytes.
    """
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def verify_signature(payload: dict[str, Any], secret: str, signature: str) -> bool:
    """
    Constant-time comparison of a recomputed signature against a
    received one. Used by receivers (and by our own tests) to confirm
    payload integrity — never compare signatures with `==` directly,
    as naive string comparison leaks timing information.
    """
    expected = sign_payload(payload, secret)
    return hmac.compare_digest(expected, signature)
