"""Small client for the HackerRank for Work v4 hiring API.

Supports OAuth client credentials and API-key Basic authentication.
Only GET requests are retried automatically; invitation writes are never
retried because a timeout can leave their outcome ambiguous.
"""
from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

import httpx

API_BASE_URL = "https://www.hackerrank.com/x/api/v4"
OAUTH_TOKEN_URL = "https://appgateway.hackerrank.com/authn/v1/integration/oauth2/token"
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class HackerRankAPIError(RuntimeError):
    """An HTTP or protocol error returned while calling HackerRank."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(f"HackerRank API returned HTTP {status_code}: {message}")
        self.status_code = status_code


class HackerRankProtocolError(RuntimeError):
    """A successful response did not match the documented API shape."""


class HackerRankClient:
    """Authenticated client for HackerRank for Work API v4."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        client_id: str | None = None,
        client_secret: str | None = None,
        http_client: httpx.Client | None = None,
        timeout_seconds: float = 15.0,
        max_retries: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        oauth_values = (client_id, client_secret)
        if bool(api_key) == all(bool(value) for value in oauth_values):
            raise ValueError("Provide either api_key or both client_id and client_secret.")
        if any(oauth_values) and not all(oauth_values):
            raise ValueError("client_id and client_secret must be provided together.")
        if max_retries < 0:
            raise ValueError("max_retries cannot be negative.")

        self._api_key = api_key
        self._client_id = client_id
        self._client_secret = client_secret
        self._http = http_client or httpx.Client(timeout=timeout_seconds)
        self._owns_http = http_client is None
        self._timeout = timeout_seconds
        self._max_retries = max_retries
        self._sleep = sleep
        self._access_token: str | None = None
        self._token_expires_at = 0.0

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> "HackerRankClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _bearer_token(self) -> str:
        if self._access_token and time.monotonic() < self._token_expires_at:
            return self._access_token

        response = self._http.post(
            OAUTH_TOKEN_URL,
            data={
                "grant_type": "client_credentials",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
            },
            timeout=self._timeout,
        )
        if response.is_error:
            raise HackerRankAPIError(response.status_code, response.text[:500])
        try:
            payload = response.json()
            token = payload["access_token"]
            expires_in = int(payload.get("expires_in", 3600))
        except (ValueError, KeyError, TypeError) as exc:
            raise HackerRankProtocolError(
                "OAuth token response is missing access_token or expires_in."
            ) from exc
        if not isinstance(token, str) or not token or expires_in <= 0:
            raise HackerRankProtocolError(
                "OAuth token response contains an invalid token or expiry."
            )
        self._access_token = token
        self._token_expires_at = time.monotonic() + max(1, expires_in - 30)
        return token

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        headers: dict[str, str] = {"Accept": "application/json"}
        auth: httpx.BasicAuth | None = None
        if self._api_key:
            auth = httpx.BasicAuth(self._api_key, "")
        else:
            headers["Authorization"] = f"Bearer {self._bearer_token()}"

        url = f"{API_BASE_URL}/{path.lstrip('/')}"
        attempts = self._max_retries + 1 if method.upper() == "GET" else 1
        for attempt in range(attempts):
            response = self._http.request(
                method,
                url,
                params=params,
                json=json_body,
                headers=headers,
                auth=auth,
                timeout=self._timeout,
            )
            if response.status_code not in RETRYABLE_STATUS_CODES or attempt + 1 >= attempts:
                break
            retry_after = response.headers.get("Retry-After")
            try:
                delay = float(retry_after) if retry_after is not None else 0.25 * (2**attempt)
            except ValueError:
                delay = 0.25 * (2**attempt)
            self._sleep(min(max(delay, 0.0), 5.0))

        if response.is_error:
            raise HackerRankAPIError(response.status_code, response.text[:500])
        if response.status_code == 204 or not response.content:
            return None
        content_type = response.headers.get("Content-Type", "")
        if "application/json" not in content_type:
            return response.text
        try:
            return response.json()
        except ValueError as exc:
            raise HackerRankProtocolError("HackerRank returned malformed JSON.") from exc

    @staticmethod
    def _page_records(payload: Any, resource_name: str) -> list[dict[str, Any]]:
        if isinstance(payload, list):
            records = payload
        elif isinstance(payload, dict):
            records = None
            for key in ("data", "items", "results", resource_name):
                value = payload.get(key)
                if isinstance(value, list):
                    records = value
                    break
            if records is None:
                raise HackerRankProtocolError(
                    f"Expected a list of {resource_name} in the paginated response."
                )
        else:
            raise HackerRankProtocolError("Expected a JSON object or list from HackerRank.")
        if not all(isinstance(item, dict) for item in records):
            raise HackerRankProtocolError(
                f"The {resource_name} response contains a non-object record."
            )
        return records

    def _list_pages(
        self,
        path: str,
        *,
        resource_name: str,
        params: dict[str, Any] | None = None,
        page_size: int = 100,
    ) -> Iterator[dict[str, Any]]:
        if not 1 <= page_size <= 100:
            raise ValueError("page_size must be between 1 and 100.")
        offset = 0
        base_params = dict(params or {})
        while True:
            page_params = {**base_params, "limit": page_size, "offset": offset}
            payload = self._request("GET", path, params=page_params)
            records = self._page_records(payload, resource_name)
            yield from records
            if len(records) < page_size:
                return
            offset += len(records)

    def list_tests(
        self, *, state: str = "active", page_size: int = 100
    ) -> Iterator[dict[str, Any]]:
        """Yield tests visible to the connected HackerRank company."""
        if state not in {"active", "archived"}:
            raise ValueError("state must be 'active' or 'archived'.")
        return self._list_pages(
            "tests", resource_name="tests", params={"state": state}, page_size=page_size
        )

    def list_test_candidates(
        self, test_id: str, *, page_size: int = 100
    ) -> Iterator[dict[str, Any]]:
        """Yield candidates invited to a test, including their status and score."""
        if not test_id.strip():
            raise ValueError("test_id cannot be blank.")
        return self._list_pages(
            f"tests/{test_id}/candidates",
            resource_name="candidates",
            page_size=page_size,
        )

    def search_test_candidates(
        self,
        test_id: str,
        search: str,
        *,
        page_size: int = 100,
    ) -> Iterator[dict[str, Any]]:
        """Search a test's candidates by name, email or tags."""
        if not test_id.strip() or not search.strip():
            raise ValueError("test_id and search cannot be blank.")
        return self._list_pages(
            f"tests/{test_id}/candidates/search",
            resource_name="candidates",
            params={"search": search},
            page_size=page_size,
        )

    def get_test_candidate(
        self,
        test_id: str,
        candidate_id: str,
        *,
        additional_fields: list[str] | None = None,
        expand: list[str] | None = None,
    ) -> dict[str, Any]:
        """Fetch one candidate attempt, optionally including detailed report fields."""
        if not test_id.strip() or not candidate_id.strip():
            raise ValueError("test_id and candidate_id cannot be blank.")
        params: dict[str, Any] = {}
        if additional_fields:
            params["additional_fields"] = ",".join(additional_fields)
        if expand:
            params["expand"] = ",".join(expand)
        result = self._request(
            "GET",
            f"tests/{test_id}/candidates/{candidate_id}",
            params=params or None,
        )
        if not isinstance(result, dict):
            raise HackerRankProtocolError("Test candidate response was not a JSON object.")
        return result

    def get_candidate_report_url(self, test_id: str, candidate_id: str) -> str:
        """Return HackerRank's temporary report URL once the report is ready."""
        if not test_id.strip() or not candidate_id.strip():
            raise ValueError("test_id and candidate_id cannot be blank.")
        result = self._request(
            "GET",
            f"tests/{test_id}/candidates/{candidate_id}/pdf",
            params={"format": "url"},
        )
        if not isinstance(result, str):
            raise HackerRankProtocolError("HackerRank did not return a report download URL.")
        result = result.strip()
        if not result.startswith("https://"):
            raise HackerRankProtocolError("HackerRank did not return an HTTPS report download URL.")
        return result

    def update_test_candidate(
        self,
        test_id: str,
        candidate_id: str,
        *,
        ats_state: int | None = None,
        tags: list[str] | None = None,
        invite_metadata: dict[str, Any] | None = None,
        test_finish_url: str | None = None,
        test_result_url: str | None = None,
        accept_result_updates: bool | None = None,
        webhook_authentication: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Update ATS linkage and result callback settings for a test candidate."""
        if not test_id.strip() or not candidate_id.strip():
            raise ValueError("test_id and candidate_id cannot be blank.")
        body: dict[str, Any] = {}
        if ats_state is not None:
            if not 1 <= ats_state <= 22:
                raise ValueError("ats_state must be between 1 and 22.")
            body["ats_state"] = ats_state
        if tags is not None:
            body["tags"] = tags
        if invite_metadata is not None:
            body["invite_metadata"] = invite_metadata
        if test_finish_url is not None:
            body["test_finish_url"] = test_finish_url
        if test_result_url is not None:
            body["test_result_url"] = test_result_url
        if accept_result_updates is not None:
            body["accept_result_updates"] = accept_result_updates
        if webhook_authentication is not None:
            body["webhook_authentication"] = webhook_authentication
        if not body:
            raise ValueError("At least one candidate update field is required.")
        result = self._request(
            "PUT",
            f"tests/{test_id}/candidates/{candidate_id}",
            json_body=body,
        )
        if not isinstance(result, dict):
            raise HackerRankProtocolError("Updated test candidate response was not a JSON object.")
        return result

    def invite_candidate(
        self,
        test_id: str,
        *,
        email: str,
        full_name: str | None = None,
        send_email: bool = False,
        subject: str | None = None,
    ) -> dict[str, Any]:
        """Invite one candidate. Email delivery is opt-in and defaults to false."""
        if not test_id.strip() or not email.strip():
            raise ValueError("test_id and email are required.")
        body: dict[str, Any] = {"email": email, "send_email": send_email}
        if full_name:
            body["full_name"] = full_name
        if subject:
            body["subject"] = subject
        result = self._request(
            "POST", f"tests/{test_id}/candidates", json_body=body
        )
        if not isinstance(result, dict):
            raise HackerRankProtocolError(
                "Candidate invitation response was not a JSON object."
            )
        return result
