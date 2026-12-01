"""Outbound webhook URL validation with A/AAAA validation and connection pinning."""
import ipaddress
import socket
from urllib.parse import urlsplit


class DNSResolutionError(ValueError):
    """The hostname could not currently be resolved; delivery can be retried."""


_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")


def _normalized_ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        address = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _is_public_address(value: str) -> bool:
    address = _normalized_ip(value)
    return bool(address and address.is_global)


def resolve_public_http_url(url: str, *, require_https: bool = False) -> list[str]:
    """Resolve and validate every A/AAAA answer; return exact addresses to pin at connect time."""
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Webhook URL is malformed.") from exc

    if parsed.scheme not in {"http", "https"} or not hostname:
        raise ValueError("Webhook URL must use http or https and include a hostname.")
    if require_https and parsed.scheme != "https":
        raise ValueError("Webhook destinations must use HTTPS in production.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Webhook URL must not contain embedded credentials.")
    if parsed.fragment:
        raise ValueError("Webhook URL must not contain a fragment.")

    try:
        normalized_host = hostname.rstrip(".").encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise ValueError("Webhook hostname is invalid.") from exc

    if (
        not normalized_host
        or normalized_host == "localhost"
        or normalized_host.endswith(_BLOCKED_HOST_SUFFIXES)
        or "%" in normalized_host
    ):
        raise ValueError("Webhook destinations on local or scoped hostnames are not allowed.")

    literal = _normalized_ip(normalized_host)
    if literal is not None:
        addresses = [literal.compressed]
    else:
        try:
            records = socket.getaddrinfo(
                normalized_host,
                port or (443 if parsed.scheme == "https" else 80),
                family=socket.AF_UNSPEC,
                type=socket.SOCK_STREAM,
            )
        except (OSError, UnicodeError) as exc:
            raise DNSResolutionError("Webhook hostname could not be resolved.") from exc
        addresses = sorted({
            normalized.compressed
            for record in records
            if (normalized := _normalized_ip(record[4][0])) is not None
        })
        if not addresses:
            raise DNSResolutionError("Webhook hostname returned no A or AAAA addresses.")

    if any(not _is_public_address(address) for address in addresses):
        raise ValueError("Webhook destination must resolve only to public IPv4/IPv6 addresses.")
    return addresses


def validate_public_http_url(url: str, *, require_https: bool = False) -> None:
    """Validate a webhook URL; delivery workers repeat DNS validation immediately before connect."""
    resolve_public_http_url(url, require_https=require_https)
