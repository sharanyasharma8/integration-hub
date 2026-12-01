import hashlib
import hmac
import socket

import pytest

from app.utils.hmac_signer import serialize_payload, sign_payload
from app.utils.url_safety import validate_public_http_url


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/admin",
        "http://10.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://localhost/",
        "http://service.internal/",
        "file:///etc/passwd",
    ],
)
def test_rejects_non_public_webhook_destinations(url):
    with pytest.raises(ValueError):
        validate_public_http_url(url)


def test_rejects_hostname_that_resolves_to_private_ip(monkeypatch):
    record = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", 443))
    monkeypatch.setattr(
        "app.utils.url_safety.socket.getaddrinfo",
        lambda *args, **kwargs: [record],
    )

    with pytest.raises(ValueError, match="public IP"):
        validate_public_http_url("https://hooks.example.com/events")


def test_accepts_public_hostname(monkeypatch):
    record = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443))
    monkeypatch.setattr(
        "app.utils.url_safety.socket.getaddrinfo",
        lambda *args, **kwargs: [record],
    )

    validate_public_http_url("https://hooks.example.com/events")


def test_signature_matches_the_exact_canonical_body():
    payload = {"z": 1, "a": "value"}
    secret = "test-secret"
    body = serialize_payload(payload)

    assert body == b'{"a":"value","z":1}'
    assert sign_payload(payload, secret) == hmac.new(
        secret.encode(), body, hashlib.sha256
    ).hexdigest()
