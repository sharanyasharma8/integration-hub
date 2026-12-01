import socket
import threading

from app.utils.pinned_http import (
    _PinnedHTTPConnection,
    _PinnedHTTPSConnection,
    pinned_post,
)


def test_http_connection_uses_pinned_address_not_hostname(monkeypatch):
    calls = []
    fake_socket = type("FakeSocket", (), {"close": lambda self: None})()
    monkeypatch.setattr(
        "app.utils.pinned_http.socket.create_connection",
        lambda address, timeout, source_address: (calls.append((address, timeout)), fake_socket)[1],
    )

    connection = _PinnedHTTPConnection("hooks.example.com", 8080, "93.184.216.34", 2.0)
    connection.connect()
    connection.close()

    assert calls == [(("93.184.216.34", 8080), 2.0)]


def test_https_uses_original_hostname_for_sni(monkeypatch):
    calls = []
    raw_socket = type("RawSocket", (), {"close": lambda self: None})()
    wrapped_socket = type("WrappedSocket", (), {"close": lambda self: None})()

    class FakeContext:
        def wrap_socket(self, sock, server_hostname):
            calls.append(server_hostname)
            return wrapped_socket

    monkeypatch.setattr(
        "app.utils.pinned_http.socket.create_connection",
        lambda address, timeout, source_address: raw_socket,
    )
    connection = _PinnedHTTPSConnection("hooks.example.com", 443, "93.184.216.34", 2.0)
    connection._context = FakeContext()
    connection.connect()
    connection.close()

    assert calls == ["hooks.example.com"]


def test_pinned_post_sends_original_host_once_and_preserves_request_target():
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(3)
    port = listener.getsockname()[1]
    captured: list[bytes] = []

    def receive_request() -> None:
        connection, _ = listener.accept()
        connection.settimeout(3)
        chunks = []
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = connection.recv(4096)
            if not chunk:
                break
            chunks.append(chunk)
            data += chunk
        captured.append(data)
        connection.sendall(
            b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
        )
        connection.close()

    thread = threading.Thread(target=receive_request, daemon=True)
    thread.start()
    try:
        status, response_body = pinned_post(
            f"http://hooks.example.test:{port}/events?source=integration-hub",
            addresses=["127.0.0.1"],
            body=b'{"event":"test"}',
            headers={"Content-Type": "application/json"},
            timeout=2,
            max_response_bytes=256,
        )
    finally:
        thread.join(timeout=3)
        listener.close()

    request = captured[0].decode("iso-8859-1")
    host_lines = [
        line for line in request.split("\r\n")
        if line.lower().startswith("host:")
    ]
    assert status == 204
    assert response_body == ""
    assert request.startswith("POST /events?source=integration-hub HTTP/1.1\r\n")
    assert host_lines == [f"Host: hooks.example.test:{port}"]
    assert "Content-Length: 16\r\n" in request
