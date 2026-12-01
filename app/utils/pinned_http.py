"""Small HTTP/1.1 POST client that pins TCP to validated IPs without losing Host/SNI."""
import http.client
import socket
import ssl
from urllib.parse import urlsplit


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, port: int, pinned_ip: str, timeout: float):
        super().__init__(host, port=port, timeout=timeout)
        self.pinned_ip = pinned_ip

    def connect(self) -> None:
        self.sock = socket.create_connection(
            (self.pinned_ip, self.port), self.timeout, self.source_address
        )


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, pinned_ip: str, timeout: float):
        super().__init__(host, port=port, timeout=timeout, context=ssl.create_default_context())
        self.pinned_ip = pinned_ip

    def connect(self) -> None:
        raw_socket = socket.create_connection(
            (self.pinned_ip, self.port), self.timeout, self.source_address
        )
        try:
            self.sock = self._context.wrap_socket(raw_socket, server_hostname=self.host)
        except Exception:
            raw_socket.close()
            raise


def pinned_post(
    url: str,
    *,
    addresses: list[str],
    body: bytes,
    headers: dict[str, str],
    timeout: float,
    max_response_bytes: int,
) -> tuple[int, str]:
    """POST to a prevalidated address; no proxy, redirects, or second DNS lookup."""
    parsed = urlsplit(url)
    hostname = (parsed.hostname or "").rstrip(".").encode("idna").decode("ascii")
    if not hostname or not addresses:
        raise ValueError("A validated hostname and at least one pinned address are required.")
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Pinned webhook delivery supports only HTTP and HTTPS.")

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    default_port = 443 if parsed.scheme == "https" else 80
    host_header = f"[{hostname}]" if ":" in hostname else hostname
    if port != default_port:
        host_header = f"{host_header}:{port}"

    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    request_headers = dict(headers)
    request_headers["Host"] = host_header
    request_headers["Content-Length"] = str(len(body))
    connection_type = _PinnedHTTPSConnection if parsed.scheme == "https" else _PinnedHTTPConnection

    last_error: OSError | None = None
    for address in addresses:
        connection = connection_type(hostname, port, address, timeout)
        try:
            # Only fail over before request bytes are sent; a request that reached
            # the receiver must not be replayed to another address in this attempt.
            connection.connect()
        except OSError as exc:
            last_error = exc
            connection.close()
            continue

        try:
            # Disable http.client's automatic Host/Accept-Encoding headers so the
            # original hostname is sent exactly once, independently of the pinned IP.
            connection.putrequest("POST", path, skip_host=True, skip_accept_encoding=True)
            for header_name, header_value in request_headers.items():
                connection.putheader(header_name, header_value)
            connection.endheaders(body)
            response = connection.getresponse()
            response_body = response.read(max_response_bytes)
            return response.status, response_body.decode("utf-8", errors="replace")
        finally:
            connection.close()

    if last_error is not None:
        raise last_error
    raise OSError("No validated webhook destination was available.")
