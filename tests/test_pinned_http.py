from app.utils.pinned_http import _PinnedHTTPConnection, _PinnedHTTPSConnection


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
