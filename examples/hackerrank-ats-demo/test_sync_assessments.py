"""Tests for the HackerRank-to-IntegrationHub assessment sync flow."""
from __future__ import annotations

import httpx

from sync_assessments import _event_for_candidate, publish_event


def test_assessment_event_maps_completed_candidate_and_preserves_score() -> None:
    event = _event_for_candidate(
        {"id": "test-12", "name": "Backend screen"},
        {
            "id": "candidate-34",
            "email": "candidate@example.test",
            "full_name": "Taylor Example",
            "status": 7,
            "score": 88.5,
            "percentage_score": 92.2,
            "attempt_endtime": "2026-12-27T10:00:00+0000",
        },
    )

    assert event["event_type"] == "assessment.result"
    assert event["payload"] == {
        "candidate_id": "candidate-34",
        "candidate_email": "candidate@example.test",
        "candidate_name": "Taylor Example",
        "assessment_id": "test-12",
        "assessment_name": "Backend screen",
        "assessment_status": "completed",
        "hackerrank_status_code": "7",
        "score": 88.5,
        "percentage_score": 92.2,
        "attempt_endtime": "2026-12-27T10:00:00+0000",
    }
    assert len(event["idempotency_key"]) == 64


def test_idempotency_key_is_stable_for_same_attempt_snapshot() -> None:
    test = {"id": "test-12", "name": "Backend screen"}
    candidate = {"id": "candidate-34", "status": 7, "score": 88}

    first = _event_for_candidate(test, candidate)
    second = _event_for_candidate(test, candidate)

    assert first["idempotency_key"] == second["idempotency_key"]


def test_idempotency_key_changes_when_attempt_result_changes() -> None:
    test = {"id": "test-12", "name": "Backend screen"}
    original = {"id": "candidate-34", "status": 0, "score": None}
    completed = {"id": "candidate-34", "status": 7, "score": 88}

    assert _event_for_candidate(test, original)["idempotency_key"] != (
        _event_for_candidate(test, completed)["idempotency_key"]
    )


def test_publish_event_sends_api_key_and_idempotency_key() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(202, json={"deliveries_created": 1})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = publish_event(
            client,
            base_url="http://integrationhub.local/",
            api_key="demo-api-key",
            event={
                "event_type": "assessment.result",
                "payload": {"candidate_id": "candidate-34"},
                "idempotency_key": "stable-key",
            },
        )

    assert result == {"deliveries_created": 1}
    assert requests[0].url == "http://integrationhub.local/api/v1/events/trigger"
    assert requests[0].headers["X-API-Key"] == "demo-api-key"
    assert requests[0].headers["Idempotency-Key"] == "stable-key"
    assert requests[0].read() == (
        b'{"event_type":"assessment.result","payload":{"candidate_id":"candidate-34"}}'
    )


def test_idempotency_key_changes_when_percentage_score_changes() -> None:
    test = {"id": "test-12", "name": "Backend screen"}
    candidate = {"id": "candidate-34", "status": 7, "score": 88, "percentage_score": 91}
    updated = {**candidate, "percentage_score": 92}

    assert _event_for_candidate(test, candidate)["idempotency_key"] != (
        _event_for_candidate(test, updated)["idempotency_key"]
    )


def test_status_one_is_completed_but_waiting_for_report() -> None:
    event = _event_for_candidate(
        {"id": "test-12", "name": "Backend screen"},
        {"id": "candidate-34", "status": 1},
    )

    assert event["payload"]["assessment_status"] == "completed_pending_report"
    assert "score" not in event["payload"]
