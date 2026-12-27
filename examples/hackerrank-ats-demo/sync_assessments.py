"""Read HackerRank assessment activity and publish updates into IntegrationHub.

The command is read-only by default. Pass --send to publish candidate events
to the configured IntegrationHub instance. Use synthetic candidate records
for local demonstrations; production candidate data requires authorisation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from typing import Any

import httpx

from hackerrank_client import HackerRankClient, HackerRankAPIError

STATUS_LABELS = {
    "-1": "invited",
    "0": "in_progress",
    "1": "completed_pending_report",
    "7": "completed",
}


def _event_for_candidate(
    test: dict[str, Any],
    candidate: dict[str, Any],
    report_details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    candidate_id = str(candidate.get("id", "")).strip()
    email = str(candidate.get("email", "")).strip()
    status_code = str(candidate.get("status", "")).strip()
    if not candidate_id or not status_code:
        raise ValueError("Candidate record is missing its id or status.")

    payload: dict[str, Any] = {
        "candidate_id": candidate_id,
        "candidate_email": email or None,
        "assessment_id": str(test.get("id", "")),
        "assessment_name": test.get("name"),
        "assessment_status": STATUS_LABELS.get(status_code, f"status_{status_code}"),
        "hackerrank_status_code": status_code,
    }
    candidate_name = candidate.get("full_name") or candidate.get("name")
    if candidate_name:
        payload["candidate_name"] = candidate_name
    score = candidate.get("score")
    if score is not None:
        payload["score"] = score
    percentage_score = candidate.get("percentage_score")
    if percentage_score is not None:
        payload["percentage_score"] = percentage_score
    if candidate.get("attempt_endtime") is not None:
        payload["attempt_endtime"] = candidate["attempt_endtime"]
    if report_details:
        # Keep the ATS payload intentionally small. Do not forward raw submissions,
        # plagiarism evidence, proctoring flags, or full reports.
        allowed_report_fields = (
            "code_quality_score",
            "code_quality_grade",
            "scores_skills_split",
            "scores_sections_split",
        )
        summary = {
            key: report_details[key]
            for key in allowed_report_fields
            if report_details.get(key) is not None
        }
        if summary:
            payload["report_summary"] = summary

    snapshot = json.dumps(
        {
            "test_id": test.get("id"),
            "candidate_id": candidate_id,
            "status": status_code,
            "score": score,
            "percentage_score": percentage_score,
            "attempt_endtime": candidate.get("attempt_endtime"),
            "report_summary": payload.get("report_summary"),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    idempotency_key = hashlib.sha256(snapshot.encode("utf-8")).hexdigest()
    return {
        "event_type": "assessment.result",
        "payload": payload,
        "idempotency_key": idempotency_key,
    }


def publish_event(
    client: httpx.Client,
    *,
    base_url: str,
    api_key: str,
    event: dict[str, Any],
) -> dict[str, Any]:
    response = client.post(
        f"{base_url.rstrip('/')}/api/v1/events/trigger",
        json={"event_type": event["event_type"], "payload": event["payload"]},
        headers={
            "X-API-Key": api_key,
            "Idempotency-Key": event["idempotency_key"],
        },
        timeout=15.0,
    )
    response.raise_for_status()
    return response.json()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test-id", help="Sync one test; otherwise sync all active tests.")
    parser.add_argument("--send", action="store_true", help="Publish events to IntegrationHub. Without this flag, only preview.")
    parser.add_argument(
        "--include-report-details",
        action="store_true",
        help="Fetch selected score breakdown fields for completed candidates.",
    )
    args = parser.parse_args()

    api_key = os.environ.get("HACKERRANK_API_KEY")
    client_id = os.environ.get("HACKERRANK_CLIENT_ID")
    client_secret = os.environ.get("HACKERRANK_CLIENT_SECRET")
    if not api_key and not (client_id and client_secret):
        print(
            "Set HACKERRANK_API_KEY or both HACKERRANK_CLIENT_ID and HACKERRANK_CLIENT_SECRET.",
            file=sys.stderr,
        )
        return 2

    integrationhub_url = os.environ.get("INTEGRATIONHUB_URL", "http://localhost:8000")
    integrationhub_key = os.environ.get("INTEGRATIONHUB_API_KEY")
    if args.send and not integrationhub_key:
        print("Set INTEGRATIONHUB_API_KEY before using --send.", file=sys.stderr)
        return 2

    try:
        with HackerRankClient(
            api_key=api_key,
            client_id=client_id,
            client_secret=client_secret,
        ) as hacker_rank, httpx.Client() as integrationhub:
            tests = (
                [{"id": args.test_id, "name": None}]
                if args.test_id
                else list(hacker_rank.list_tests())
            )
            published = 0
            for test in tests:
                test_id = str(test["id"])
                for candidate in hacker_rank.list_test_candidates(test_id):
                    report_details = None
                    if args.include_report_details and str(candidate.get("status")) == "7":
                        report_details = hacker_rank.get_test_candidate(
                            test_id,
                            str(candidate["id"]),
                            additional_fields=[
                                "code_quality_score",
                                "code_quality_grade",
                                "scores_skills_split",
                                "scores_sections_split",
                            ],
                        )
                    event = _event_for_candidate(test, candidate, report_details)
                    if args.send:
                        result = publish_event(
                            integrationhub,
                            base_url=integrationhub_url,
                            api_key=integrationhub_key or "",
                            event=event,
                        )
                        print(json.dumps({"candidate_id": candidate["id"], "result": result}, sort_keys=True))
                    else:
                        print(json.dumps(event, sort_keys=True))
                    published += 1
            print(f"Processed {published} candidate records.")
    except (HackerRankAPIError, httpx.HTTPError, ValueError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
