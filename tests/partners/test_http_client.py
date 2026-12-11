from __future__ import annotations

from datetime import datetime, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket
import threading
import time

import httpx
import pytest

from app.partners.client import PartnerHttpClient, parse_retry_after
from app.partners.errors import (
    PartnerFailureClassification,
    PartnerMalformedResponseError,
    PartnerTransportError,
)


BASE_URL = "https://partner.example.test/v1/catalog"


def client_for(
    handler,
    *,
    max_bytes: int = 1024,
    total_timeout: float | None = None,
) -> PartnerHttpClient:
    return PartnerHttpClient(
        BASE_URL,
        max_response_bytes=max_bytes,
        total_timeout=total_timeout,
        transport=httpx.MockTransport(handler),
    )


def test_one_request_parses_json_and_returns_typed_result() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"items": []}, headers={"Content-Type": "application/json"})

    with client_for(handler) as client:
        result = client.get_json()

    assert result.status_code == 200
    assert result.payload == {"items": []}
    assert result.content_type == "application/json"
    assert len(calls) == 1
    assert calls[0].method == "GET"


@pytest.mark.parametrize(
    ("status", "classification"),
    [
        (500, PartnerFailureClassification.TRANSIENT),
        (503, PartnerFailureClassification.TRANSIENT),
        (429, PartnerFailureClassification.RATE_LIMITED),
        (401, PartnerFailureClassification.AUTHENTICATION_FAILURE),
        (403, PartnerFailureClassification.AUTHORIZATION_FAILURE),
        (404, PartnerFailureClassification.HTTP_ERROR),
    ],
)
def test_http_statuses_have_explicit_failure_classification(status, classification) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, headers={"Retry-After": "3"})

    with client_for(handler) as client:
        with pytest.raises(PartnerTransportError) as raised:
            client.get_json()

    assert raised.value.classification == classification
    assert raised.value.status_code == status
    if status == 429:
        assert raised.value.retry_after_seconds == 3


def test_retry_after_supports_delta_seconds_and_http_date() -> None:
    now = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)
    http_date = format_datetime(datetime(2026, 12, 11, 10, 0, 8, tzinfo=timezone.utc))

    assert parse_retry_after("4") == 4
    assert parse_retry_after("-3") == 0
    assert parse_retry_after(http_date, now=now) == 8
    assert parse_retry_after("not-a-date") is None


def test_read_and_connection_timeouts_are_transient_without_retrying() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ReadTimeout("private transport detail", request=request)

    with client_for(handler) as client:
        with pytest.raises(PartnerTransportError) as raised:
            client.get_json()

    assert raised.value.classification == PartnerFailureClassification.TRANSIENT
    assert len(calls) == 1
    assert "private transport detail" not in str(raised.value)


def test_oversized_response_is_rejected_before_json_parsing() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b'{"payload":"' + (b"x" * 100) + b'"}',
            headers={"Content-Type": "application/json"},
        )

    with client_for(handler, max_bytes=20) as client:
        with pytest.raises(PartnerMalformedResponseError) as raised:
            client.get_json()

    assert raised.value.classification == PartnerFailureClassification.MALFORMED_RESPONSE
    assert "body-size" in str(raised.value)


def test_malformed_json_and_non_json_content_types_are_rejected() -> None:
    handlers = [
        lambda request: httpx.Response(200, content=b"{", headers={"Content-Type": "application/json"}),
        lambda request: httpx.Response(200, text="not json", headers={"Content-Type": "text/plain"}),
    ]
    for handler in handlers:
        with client_for(handler) as client:
            with pytest.raises(PartnerMalformedResponseError):
                client.get_json()


def test_redirects_are_not_followed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://elsewhere.example.test/"})

    with client_for(handler) as client:
        with pytest.raises(PartnerTransportError) as raised:
            client.get_json()

    assert raised.value.classification == PartnerFailureClassification.HTTP_ERROR
    assert raised.value.status_code == 302


@pytest.mark.parametrize(
    "url",
    [
        "http://partner.example.test/catalog",
        "https://user:pass@partner.example.test/catalog",
        "https://partner.example.test/catalog?override=1",
        "https://partner.example.test/catalog#frag",
    ],
)
def test_client_rejects_untrusted_or_unsafe_endpoint_configuration(url: str) -> None:
    with pytest.raises(ValueError):
        PartnerHttpClient(url)


def test_custom_headers_are_sent_without_being_exposed_in_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer secret-token"
        return httpx.Response(401)

    with PartnerHttpClient(
        BASE_URL,
        headers={"Authorization": "Bearer secret-token"},
        transport=httpx.MockTransport(handler),
    ) as client:
        with pytest.raises(PartnerTransportError) as raised:
            client.get_json()

    assert "secret-token" not in str(raised.value)



def test_total_timeout_catches_slow_response_even_when_read_timeout_is_not_exceeded() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        time.sleep(0.05)
        return httpx.Response(
            200,
            json={"items": []},
            headers={"Content-Type": "application/json"},
        )

    with client_for(handler, total_timeout=0.01) as client:
        with pytest.raises(PartnerTransportError) as raised:
            client.get_json()

    assert raised.value.classification == PartnerFailureClassification.TRANSIENT
    assert "total time budget" in str(raised.value)
    assert len(calls) == 1



@pytest.mark.parametrize(
    "value",
    [0.0, -1.0, float("nan"), float("inf"), float("-inf"), True, "1"],
)
def test_total_timeout_must_be_finite_and_positive(value: object) -> None:
    with pytest.raises(ValueError, match="finite positive number"):
        PartnerHttpClient(BASE_URL, total_timeout=value)


def test_total_timeout_detects_overrun_between_streamed_chunks() -> None:
    class SlowChunks(httpx.SyncByteStream):
        def __iter__(self):
            yield b'{"items":'
            time.sleep(0.05)
            yield b"[]}"

        def close(self) -> None:
            return None

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            stream=SlowChunks(),
            headers={"Content-Type": "application/json"},
            request=request,
        )

    with client_for(handler, total_timeout=0.01) as client:
        with pytest.raises(PartnerTransportError) as raised:
            client.get_json()

    assert raised.value.classification == PartnerFailureClassification.TRANSIENT
    assert "total time budget" in str(raised.value)


def test_total_timeout_caps_each_network_read_by_the_remaining_budget() -> None:
    request_count = 0

    class DelayedBodyHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:
            nonlocal request_count
            request_count += 1

            # Spend most of the budget receiving response headers.
            time.sleep(0.15)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            body_length = len(b'{"items":[]}')
            self.send_header("Content-Length", str(body_length))
            self.end_headers()
            self.wfile.flush()

            # The first portion arrives before the deadline, but the next
            # blocking socket read must use the smaller remaining budget.
            self.wfile.write(b'{"items":')
            self.wfile.flush()
            time.sleep(0.12)
            try:
                time.sleep(0.7)
                self.wfile.write(b'[]}')
                self.wfile.flush()
            except OSError:
                # The client should have timed out and closed its response.
                pass

        def log_message(self, format: str, *args: object) -> None:
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), DelayedBodyHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    endpoint = f"http://127.0.0.1:{server.server_port}/catalog"
    total_timeout = 0.5

    try:
        started = time.monotonic()
        with PartnerHttpClient(
            endpoint,
            connect_timeout=1.0,
            read_timeout=1.0,
            total_timeout=total_timeout,
        ) as client:
            with pytest.raises(PartnerTransportError) as raised:
                client.get_json()
        elapsed = time.monotonic() - started
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=1.0)

    assert raised.value.classification == PartnerFailureClassification.TRANSIENT
    assert "total time budget" in str(raised.value)
    assert request_count == 1
    assert elapsed < total_timeout + 0.18


def test_total_timeout_detects_but_does_not_cancel_trickling_response_headers() -> None:
    headers_sent = threading.Event()

    class TricklingHeaderHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self) -> None:
            super().setup()
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

        def do_GET(self) -> None:
            # Each byte arrives well within the per-read inactivity timeout,
            # but the complete header block takes longer than total_timeout.
            header = (
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: application/json\r\n"
                b"Content-Length: 12\r\n"
                b"Connection: close\r\n"
                b"\r\n"
            )
            for byte in header:
                self.wfile.write(bytes((byte,)))
                self.wfile.flush()
                time.sleep(0.005)
            headers_sent.set()

        def log_message(self, format: str, *args: object) -> None:
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), TricklingHeaderHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    endpoint = f"http://127.0.0.1:{server.server_port}/catalog"
    total_timeout = 0.1

    try:
        started = time.monotonic()
        with PartnerHttpClient(
            endpoint,
            connect_timeout=1.0,
            read_timeout=1.0,
            total_timeout=total_timeout,
        ) as client:
            with pytest.raises(PartnerTransportError) as raised:
                client.get_json()
        elapsed = time.monotonic() - started
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=1.0)

    assert headers_sent.is_set()
    assert raised.value.classification == PartnerFailureClassification.TRANSIENT
    assert "total time budget" in str(raised.value)
    # This is intentionally a detection contract, not a hard cancellation
    # contract: HTTPX finishes parsing the trickled headers, then get_json()
    # observes that the overall budget has already elapsed.
    assert elapsed > total_timeout
