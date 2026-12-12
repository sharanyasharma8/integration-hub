"""One-shot bounded HTTP client for configured merchant catalog endpoints.

No retry loop lives here; the catalog ingestion service owns retry orchestration. The client never
follows redirects, never accepts a destination URL per request and never logs
request headers or response bodies.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Mapping
from urllib.parse import urlsplit

import httpx

from app.partners.errors import (
    PartnerFailureClassification,
    PartnerMalformedResponseError,
    PartnerTransportError,
)


@dataclass(frozen=True)
class PartnerHttpResult:
    status_code: int
    payload: Any
    content_type: str
    retry_after_seconds: float | None = None


def parse_retry_after(value: str | None, *, now: datetime | None = None) -> float | None:
    """Parse Retry-After delta-seconds or HTTP-date into a non-negative delay."""
    if value is None:
        return None
    candidate = value.strip()
    if not candidate:
        return None
    try:
        seconds = float(candidate)
    except ValueError:
        try:
            target = parsedate_to_datetime(candidate)
            if target.tzinfo is None:
                target = target.replace(tzinfo=timezone.utc)
            current = now or datetime.now(timezone.utc)
            if current.tzinfo is None:
                current = current.replace(tzinfo=timezone.utc)
            seconds = (target - current).total_seconds()
        except (TypeError, ValueError, OverflowError):
            return None
    if seconds != seconds or seconds in {float("inf"), float("-inf")}:
        return None
    return max(0.0, seconds)




class _DeadlineAwareNetworkStream:
    """Apply the current remaining budget to each blocking HTTPX socket read.

    HTTPX's synchronous public streaming API exposes one read timeout for the
    response-body iterator. The default HTTP/1.1 transport ultimately calls the
    connection's network_stream.read for each blocking socket read. Wrapping
    that small network-stream interface lets us cap each read by the current
    deadline, rather than reusing the original body timeout.
    """

    def __init__(self, stream: Any, deadline: float) -> None:
        self._stream = stream
        self._deadline = deadline

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise httpx.ReadTimeout("Partner request exceeded its total time budget.")
        effective_timeout = remaining if timeout is None else min(timeout, remaining)
        return self._stream.read(max_bytes, timeout=effective_timeout)

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._stream.write(buffer, timeout=timeout)

    def close(self) -> None:
        self._stream.close()

    def start_tls(
        self,
        ssl_context: Any,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> Any:
        stream = self._stream.start_tls(
            ssl_context,
            server_hostname=server_hostname,
            timeout=timeout,
        )
        return _DeadlineAwareNetworkStream(stream, self._deadline)

    def get_extra_info(self, info: str) -> Any:
        return self._stream.get_extra_info(info)


def _apply_deadline_to_httpx_response(response: httpx.Response, deadline: float) -> bool:
    """Wrap the default HTTPX/httpcore network stream when it is discoverable.

    Custom transports used by tests may not expose HTTPcore's response-stream
    internals. They still receive the before/after monotonic checks in
    get_json; the production default HTTPTransport uses the wrapped HTTP/1.1
    network stream.
    """
    bound_stream = getattr(response.stream, "_stream", response.stream)
    response_stream = getattr(bound_stream, "_httpcore_stream", None)
    connection_stream = getattr(response_stream, "_stream", None)
    connection = getattr(connection_stream, "_connection", None)
    network_stream = getattr(connection, "_network_stream", None)
    if network_stream is None:
        return False

    connection._network_stream = _DeadlineAwareNetworkStream(
        network_stream,
        deadline,
    )
    return True


class PartnerHttpClient:
    """HTTP GET wrapper for one configured partner catalog endpoint."""

    def __init__(
        self,
        endpoint_url: str,
        *,
        connect_timeout: float = 3.0,
        read_timeout: float = 10.0,
        write_timeout: float = 5.0,
        pool_timeout: float = 3.0,
        max_response_bytes: int = 1_048_576,
        total_timeout: float | None = None,
        headers: Mapping[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        parsed = urlsplit(endpoint_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("A trusted absolute partner endpoint URL is required.")
        if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("HTTP is allowed only for loopback partner simulators.")
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be positive.")
        if total_timeout is not None:
            try:
                valid_total_timeout = (
                    not isinstance(total_timeout, bool)
                    and isinstance(total_timeout, (int, float))
                    and math.isfinite(total_timeout)
                    and total_timeout > 0
                )
            except (TypeError, OverflowError):
                valid_total_timeout = False
            if not valid_total_timeout:
                raise ValueError(
                    "total_timeout must be a finite positive number when supplied."
                )
            total_timeout = float(total_timeout)

        self._endpoint_url = endpoint_url.rstrip("/")
        self._max_response_bytes = max_response_bytes
        self._total_timeout = total_timeout
        self._headers = dict(headers or {})
        # Keep each blocking phase bounded by the supplied budget. The
        # monotonic checks below detect overruns between phases/chunks; the
        # synchronous client cannot forcibly interrupt a read already in flight.
        if total_timeout is not None:
            connect_timeout = min(connect_timeout, total_timeout)
            read_timeout = min(read_timeout, total_timeout)
            write_timeout = min(write_timeout, total_timeout)
            pool_timeout = min(pool_timeout, total_timeout)
        timeout = httpx.Timeout(
            connect=connect_timeout,
            read=read_timeout,
            write=write_timeout,
            pool=pool_timeout,
        )
        self._client = httpx.Client(
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
            trust_env=False,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "PartnerHttpClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def get_json(self) -> PartnerHttpResult:
        """Make one bounded GET with best-effort total-budget overrun detection."""
        deadline = (
            None
            if self._total_timeout is None
            else time.monotonic() + self._total_timeout
        )

        def enforce_total_deadline() -> None:
            if deadline is not None and time.monotonic() >= deadline:
                raise PartnerTransportError(
                    "Partner request exceeded its total time budget.",
                    PartnerFailureClassification.TRANSIENT,
                )

        try:
            enforce_total_deadline()
            with self._client.stream("GET", self._endpoint_url, headers=self._headers) as response:
                enforce_total_deadline()
                if deadline is not None:
                    _apply_deadline_to_httpx_response(response, deadline)
                retry_after = parse_retry_after(response.headers.get("Retry-After"))
                status = response.status_code
                if status == 401:
                    raise PartnerTransportError(
                        "Partner rejected the configured credentials.",
                        PartnerFailureClassification.AUTHENTICATION_FAILURE,
                        status_code=status,
                    )
                if status == 403:
                    raise PartnerTransportError(
                        "Partner denied access to the configured catalog.",
                        PartnerFailureClassification.AUTHORIZATION_FAILURE,
                        status_code=status,
                    )
                if status == 429:
                    raise PartnerTransportError(
                        "Partner rate limit was reached.",
                        PartnerFailureClassification.RATE_LIMITED,
                        status_code=status,
                        retry_after_seconds=retry_after,
                    )
                if status in {408, 425} or 500 <= status <= 599:
                    raise PartnerTransportError(
                        f"Partner returned HTTP {status}.",
                        PartnerFailureClassification.TRANSIENT,
                        status_code=status,
                        retry_after_seconds=retry_after,
                    )
                if status < 200 or status >= 300:
                    raise PartnerTransportError(
                        f"Partner returned non-success HTTP status {status}.",
                        PartnerFailureClassification.HTTP_ERROR,
                        status_code=status,
                    )

                content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                if content_type != "application/json" and not content_type.endswith("+json"):
                    raise PartnerMalformedResponseError(
                        "Partner response did not declare a JSON content type.",
                        PartnerFailureClassification.MALFORMED_RESPONSE,
                        status_code=status,
                    )

                chunks: list[bytes] = []
                total = 0
                body_iterator = iter(response.iter_bytes())
                while True:
                    # Check before requesting the next chunk. The deadline-aware
                    # network stream independently caps each blocking socket read
                    # by the then-current remaining budget.
                    enforce_total_deadline()
                    try:
                        chunk = next(body_iterator)
                    except StopIteration:
                        break
                    enforce_total_deadline()
                    total += len(chunk)
                    if total > self._max_response_bytes:
                        raise PartnerMalformedResponseError(
                            "Partner response exceeded the configured body-size limit.",
                            PartnerFailureClassification.MALFORMED_RESPONSE,
                            status_code=status,
                        )
                    chunks.append(chunk)

                enforce_total_deadline()
                try:
                    payload = json.loads(b"".join(chunks))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise PartnerMalformedResponseError(
                        "Partner response contained invalid JSON.",
                        PartnerFailureClassification.MALFORMED_RESPONSE,
                        status_code=status,
                    ) from exc

                enforce_total_deadline()
                return PartnerHttpResult(
                    status_code=status,
                    payload=payload,
                    content_type=content_type,
                    retry_after_seconds=retry_after,
                )
        except PartnerTransportError:
            raise
        except PartnerMalformedResponseError:
            raise
        except (httpx.ConnectTimeout, httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout) as exc:
            message = (
                "Partner request exceeded its total time budget."
                if deadline is not None and time.monotonic() >= deadline
                else "Partner request timed out."
            )
            raise PartnerTransportError(
                message,
                PartnerFailureClassification.TRANSIENT,
            ) from exc
        except (httpx.ConnectError, httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError) as exc:
            raise PartnerTransportError(
                "Partner connection failed.",
                PartnerFailureClassification.TRANSIENT,
            ) from exc
        except httpx.RequestError as exc:
            raise PartnerTransportError(
                "Partner transport failed.",
                PartnerFailureClassification.TRANSIENT,
            ) from exc
