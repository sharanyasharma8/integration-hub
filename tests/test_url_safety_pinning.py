import socket

import pytest

from app.utils.url_safety import DNSResolutionError, resolve_public_http_url


def _record(family: int, address: str):
    sockaddr = (address, 443, 0, 0) if family == socket.AF_INET6 else (address, 443)
    return (family, socket.SOCK_STREAM, 6, "", sockaddr)


def test_resolves_and_returns_all_public_ipv4_and_ipv6(monkeypatch):
    monkeypatch.setattr(
        "app.utils.url_safety.socket.getaddrinfo",
        lambda *args, **kwargs: [
            _record(socket.AF_INET, "1.1.1.1"),
            _record(socket.AF_INET6, "2606:4700:4700::1111"),
        ],
    )
    assert resolve_public_http_url("https://hooks.example.com/events") == [
        "1.1.1.1", "2606:4700:4700::1111",
    ]


def test_rejects_mixed_public_and_private_answers(monkeypatch):
    monkeypatch.setattr(
        "app.utils.url_safety.socket.getaddrinfo",
        lambda *args, **kwargs: [
            _record(socket.AF_INET, "1.1.1.1"),
            _record(socket.AF_INET, "10.0.0.8"),
        ],
    )
    with pytest.raises(ValueError, match="public IPv4/IPv6"):
        resolve_public_http_url("https://hooks.example.com/events")


def test_dns_failure_is_distinguished_for_delivery_retry(monkeypatch):
    monkeypatch.setattr(
        "app.utils.url_safety.socket.getaddrinfo",
        lambda *args, **kwargs: (_ for _ in ()).throw(socket.gaierror("temporary resolver failure")),
    )
    with pytest.raises(DNSResolutionError):
        resolve_public_http_url("https://hooks.example.com/events")


def test_production_webhooks_require_https():
    with pytest.raises(ValueError, match="HTTPS"):
        resolve_public_http_url("http://1.1.1.1/events", require_https=True)
