"""Tests for the HackerRank for Work API client."""
from __future__ import annotations

import httpx
import pytest

from hackerrank_client import (
    API_BASE_URL,
    OAUTH_TOKEN_URL,
    HackerRankAPIError,
    HackerRankProtocolError,
    HackerRankClient,
)


def test_api_key_authentication_and_test_pagination() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.headers["Authorization"].startswith("Basic ")
        offset = int(request.url.params["offset"])
        records = [{"id": str(index), "name": f"Test {index}"} for index in range(offset, offset + (2 if offset == 0 else 1))]
        return httpx.Response(200, json={"data": records})

    transport = httpx.MockTransport(handler)
    http = httpx.Client(transport=transport)
    with HackerRankClient(api_key="test-api-key", http_client=http, max_retries=0) as client:
        tests = list(client.list_tests(page_size=2))
    http.close()

    assert [item["id"] for item in tests] == ["0", "1", "2"]
    assert len(seen) == 2
    assert str(seen[0].url).startswith(f"{API_BASE_URL}/tests")


def test_oauth_token_is_reused_for_api_requests() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if str(request.url) == OAUTH_TOKEN_URL:
            return httpx.Response(200, json={"access_token": "short-lived-token", "expires_in": 3600})
        return httpx.Response(200, json={"data": []})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with HackerRankClient(
        client_id="client-id",
        client_secret="client-secret",
        http_client=http,
        max_retries=0,
    ) as client:
        list(client.list_tests())
        list(client.list_tests())
    http.close()

    assert calls.count(OAUTH_TOKEN_URL) == 1
    assert calls.count(f"{API_BASE_URL}/tests?state=active&limit=100&offset=0") == 2


def test_get_retries_rate_limit_but_post_is_not_retried() -> None:
    calls: list[str] = []
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, json={"data": []})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with HackerRankClient(
        api_key="test-api-key",
        http_client=http,
        max_retries=2,
        sleep=sleeps.append,
    ) as client:
        list(client.list_tests())
    http.close()

    assert calls == ["GET", "GET"]
    assert sleeps == [0.0]


def test_invitation_is_not_retried_on_server_error() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, json={"error": "temporary"})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with HackerRankClient(api_key="test-api-key", http_client=http, max_retries=3) as client:
        with pytest.raises(HackerRankAPIError) as error:
            client.invite_candidate("123", email="candidate@example.test")
    http.close()

    assert error.value.status_code == 503
    assert calls == 1


def test_invite_defaults_to_no_email_and_can_opt_in() -> None:
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(__import__("json").loads(request.content))
        return httpx.Response(200, json={"id": "456", "email": "candidate@example.test"})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with HackerRankClient(api_key="test-api-key", http_client=http, max_retries=0) as client:
        client.invite_candidate("123", email="candidate@example.test")
        client.invite_candidate(
            "123",
            email="candidate2@example.test",
            full_name="Candidate Two",
            send_email=True,
        )
    http.close()

    assert captured[0]["send_email"] is False
    assert captured[1]["send_email"] is True
    assert captured[1]["full_name"] == "Candidate Two"


def test_invalid_credentials_are_rejected() -> None:
    with pytest.raises(ValueError):
        HackerRankClient()
    with pytest.raises(ValueError):
        HackerRankClient(client_id="only-client-id")
    with pytest.raises(ValueError):
        HackerRankClient(api_key="key", client_id="id", client_secret="secret")



def test_search_test_candidates_uses_search_endpoint_and_paginates() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"data": [{"id": "77", "email": "jane@example.test"}]})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with HackerRankClient(api_key="key", http_client=http, max_retries=0) as client:
        found = list(client.search_test_candidates("123", "jane"))
    http.close()

    assert found[0]["id"] == "77"
    assert requests[0].url.path.endswith("/tests/123/candidates/search")
    assert requests[0].url.params["search"] == "jane"


def test_get_candidate_details_requests_only_selected_additional_fields() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"id": "456", "status": 7, "score": 92})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with HackerRankClient(api_key="key", http_client=http, max_retries=0) as client:
        candidate = client.get_test_candidate(
            "123",
            "456",
            additional_fields=["code_quality_score", "copy_paste"],
            expand=["questions"],
        )
    http.close()

    assert candidate["score"] == 92
    assert captured[0].url.path.endswith("/tests/123/candidates/456")
    assert captured[0].url.params["additional_fields"] == "code_quality_score,copy_paste"
    assert captured[0].url.params["expand"] == "questions"


def test_report_url_uses_documented_pdf_url_format() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/tests/123/candidates/456/pdf")
        assert request.url.params["format"] == "url"
        return httpx.Response(200, text="https://reports.example.test/report.pdf ")

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with HackerRankClient(api_key="key", http_client=http, max_retries=0) as client:
        url = client.get_candidate_report_url("123", "456")
    http.close()

    assert url == "https://reports.example.test/report.pdf"


def test_update_candidate_links_ats_application_and_result_callback() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"id": "456", "invite_metadata": {"ats_application_id": "APP-9"}})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with HackerRankClient(api_key="key", http_client=http, max_retries=0) as client:
        result = client.update_test_candidate(
            "123",
            "456",
            ats_state=2,
            tags=["backend", "screen"],
            invite_metadata={"ats_application_id": "APP-9"},
            test_result_url="https://ats.example.test/hackerrank/results",
            accept_result_updates=True,
        )
    http.close()

    assert result["invite_metadata"]["ats_application_id"] == "APP-9"
    assert captured[0].method == "PUT"
    assert captured[0].url.path.endswith("/tests/123/candidates/456")
    body = __import__("json").loads(captured[0].content)
    assert body["ats_state"] == 2
    assert body["invite_metadata"] == {"ats_application_id": "APP-9"}
    assert body["accept_result_updates"] is True


def test_update_candidate_rejects_invalid_pipeline_state_and_empty_body() -> None:
    http = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})))
    with HackerRankClient(api_key="key", http_client=http, max_retries=0) as client:
        with pytest.raises(ValueError):
            client.update_test_candidate("123", "456", ats_state=23)
        with pytest.raises(ValueError):
            client.update_test_candidate("123", "456")
    http.close()



def test_candidate_event_can_include_selected_report_summary() -> None:
    import importlib.util
    from pathlib import Path

    module_path = Path(__file__).with_name("sync_assessments.py")
    spec = importlib.util.spec_from_file_location("sync_assessments_demo", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)

    event = module._event_for_candidate(
        {"id": "123", "name": "Backend Screen"},
        {
            "id": "456",
            "email": "candidate@example.test",
            "status": 7,
            "score": 88,
            "attempt_endtime": "2026-12-27T10:00:00+0000",
        },
        {
            "code_quality_score": 92,
            "code_quality_grade": "A",
            "scores_skills_split": {"Python": 45},
            "plagiarism_report": {"sensitive": "do not forward"},
            "copy_paste": True,
            "raw_submission": "do not forward",
        },
    )

    assert event["payload"]["assessment_status"] == "completed"
    assert event["payload"]["report_summary"] == {
        "code_quality_score": 92,
        "code_quality_grade": "A",
        "scores_skills_split": {"Python": 45},
    }
    assert "plagiarism_report" not in event["payload"]["report_summary"]
    assert "raw_submission" not in event["payload"]["report_summary"]



def test_invite_cli_previews_without_creating_an_invitation(monkeypatch, capsys) -> None:
    import importlib.util
    import sys
    from pathlib import Path

    module_path = Path(__file__).with_name("invite_candidate.py")
    spec = importlib.util.spec_from_file_location("invite_candidate_demo", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)

    monkeypatch.delenv("HACKERRANK_API_KEY", raising=False)
    monkeypatch.delenv("HACKERRANK_CLIENT_ID", raising=False)
    monkeypatch.delenv("HACKERRANK_CLIENT_SECRET", raising=False)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "invite_candidate.py",
            "--test-id",
            "123",
            "--email",
            "candidate@example.test",
            "--ats-application-id",
            "APP-42",
            "--result-url",
            "https://ats.example.test/hackerrank/results",
            "--accept-result-updates",
        ],
    )

    assert module.main() == 0
    output = capsys.readouterr()
    assert '"mode": "preview"' in output.out
    assert '"ats_application_id": "APP-42"' in output.out
    assert '"test_result_url": "https://ats.example.test/hackerrank/results"' in output.out
    assert '"accept_result_updates": true' in output.out
    assert "Pass --confirm" in output.err



def test_report_url_rejects_insecure_http_links() -> None:
    http = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, text="http://reports.example.test/report.pdf")
        )
    )
    with HackerRankClient(api_key="key", http_client=http, max_retries=0) as client:
        with pytest.raises(HackerRankProtocolError, match="HTTPS report download URL"):
            client.get_candidate_report_url("123", "456")
    http.close()
