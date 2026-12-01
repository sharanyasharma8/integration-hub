"""Outbound webhook URL validation to reduce SSRF exposure."""

import ipaddress
import socket
from urllib.parse import urlsplit


_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")


def _is_public_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_global


def validate_public_http_url(url: str) -> None:
    """Reject non-HTTP(S), local, private, reserved, and unresolved destinations.

    The check is repeated by the delivery worker immediately before connecting.
    Redirects and environment-configured proxies are disabled by the worker too.
    """
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Webhook URL is malformed.") from exc

    if parsed.scheme not in {"http", "https"} or not hostname:
        raise ValueError("Webhook URL must use http or https and include a hostname.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Webhook URL must not contain embedded credentials.")

    normalized_host = hostname.rstrip(".").lower()
    if (
        normalized_host == "localhost"
        or normalized_host.endswith(_BLOCKED_HOST_SUFFIXES)
    ):
        raise ValueError("Webhook destinations on local hostnames are not allowed.")

    try:
        ipaddress.ip_address(normalized_host)
        addresses = {normalized_host}
    except ValueError:
        try:
            records = socket.getaddrinfo(
                normalized_host,
                port or (443 if parsed.scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )
        except OSError as exc:
            raise ValueError("Webhook hostname could not be resolved.") from exc
        addresses = {record[4][0] for record in records}

    if not addresses or any(not _is_public_address(address) for address in addresses):
        raise ValueError("Webhook destination must resolve only to public IP addresses.")
