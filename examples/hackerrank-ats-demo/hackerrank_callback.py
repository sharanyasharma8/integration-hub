"""Authenticated HackerRank for Work result callback handling.

HackerRank documents bearer-token and basic-auth callback credentials. The
receiver accepts a bounded JSON result, stores only ATS-safe summary fields,
and uses a payload fingerprint for idempotent delivery handling.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from collections.abc import Mapping
from threading import Lock
from typing import Any


def _header(headers: Mapping[str, str], name: str) -> str:
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return str(value).strip()
    return ""


def _authenticated(headers: Mapping[str, str]) -> bool:
    authorization = _header(headers, "Authorization")
    token = os.environ.get("HACKERRANK_WEBHOOK_TOKEN", "")
    username = os.environ.get("HACKERRANK_WEBHOOK_USERNAME", "")
    password = os.environ.get("HACKERRANK_WEBHOOK_PASSWORD", "")

    if token:
        supplied = authorization.removeprefix("Bearer ").strip()
        if authorization.lower().startswith("bearer ") and hmac.compare_digest(supplied, token):
            return True
    if username and password and authorization.lower().startswith("basic "):
        try:
            decoded = base64.b64decode(authorization.split(None, 1)[1], validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError, IndexError):
            return False
        expected = f"{username}:{password}"
        return hmac.compare_digest(decoded, expected)
    return False


def _first(mapping: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        value = mapping.get(key)
        if value is not None and value != "":
            return value
    return None


def _normalise_result(payload: dict[str, Any]) -> dict[str, Any]:
    data: Any = payload.get("data", payload)
    if not isinstance(data, dict):
        raise ValueError("callback data must be a JSON object")

    candidate = data.get("candidate")
    if not isinstance(candidate, dict):
        candidate = data.get("test_candidate")
    if not isinstance(candidate, dict):
        candidate = data

    test = data.get("test")
    if not isinstance(test, dict):
        test = {}

    candidate_id = _first(candidate, "candidate_id", "test_candidate_id", "id")
    if candidate_id is None:
        candidate_id = _first(data, "candidate_id", "test_candidate_id")
    if candidate_id is None:
        raise ValueError("callback is missing candidate id")

    test_id = _first(test, "id", "test_id") or _first(data, "test_id", "assessment_id")
    test_name = _first(test, "name", "title") or _first(data, "test_name", "assessment_name")
    status = _first(candidate, "status", "assessment_status") or _first(data, "status", "assessment_status")
    status_text = str(status).strip().lower() if status is not None else ""
    if status_text in {"-1", "invited"}:
        status_label = "invited"
    elif status_text in {"0", "in_progress", "in progress"}:
        status_label = "in_progress"
    elif status_text in {"1", "completed_pending_report", "pending_report"}:
        status_label = "completed_pending_report"
    elif status_text in {"7", "completed", "report_ready", "completed_with_report"}:
        status_label = "completed"
    else:
        # HackerRank calls this endpoint when a report is ready. In the absence
        # of an explicit status, receiving the report means the attempt completed.
        status_label = "completed" if not status_text else f"status_{status_text}"

    score = _first(candidate, "score", "total_score")
    if score is None:
        score = _first(data, "score", "total_score")
    percentage_score = _first(candidate, "percentage_score")
    if percentage_score is None:
        percentage_score = data.get("percentage_score")

    result: dict[str, Any] = {
        "candidate_id": str(candidate_id).strip(),
        "candidate_name": _first(candidate, "full_name", "name") or _first(data, "full_name", "candidate_name", "name"),
        "candidate_email": _first(candidate, "email") or _first(data, "email", "candidate_email"),
        "assessment_id": str(test_id) if test_id is not None else None,
        "assessment_name": test_name,
        "assessment_status": status_label,
        "score": score,
        "percentage_score": percentage_score,
    }
    for key in ("attempt_endtime", "completed_at"):
        value = _first(candidate, key) or data.get(key)
        if value is not None:
            result[key] = value

    # Keep only compact score summaries; never retain submissions or integrity data.
    allowed = ("code_quality_score", "code_quality_grade", "scores_skills_split", "scores_sections_split")
    summary = {key: candidate.get(key, data.get(key)) for key in allowed
               if candidate.get(key, data.get(key)) is not None}
    if summary:
        result["report_summary"] = summary
    return result


def process_result_callback(
    body: bytes,
    headers: Mapping[str, str],
    *,
    candidates: dict[str, dict[str, Any]],
    seen_events: set[str],
    lock: Lock,
) -> tuple[int, dict[str, Any]]:
    """Validate and apply one HackerRank result callback."""
    if not (
        os.environ.get("HACKERRANK_WEBHOOK_TOKEN")
        or (os.environ.get("HACKERRANK_WEBHOOK_USERNAME") and os.environ.get("HACKERRANK_WEBHOOK_PASSWORD"))
    ):
        return 503, {"error": "callback_authentication_not_configured"}
    if not _authenticated(headers):
        return 401, {"error": "invalid_authentication"}
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return 400, {"error": "invalid_json"}
    if not isinstance(payload, dict):
        return 400, {"error": "invalid_payload"}

    try:
        result = _normalise_result(payload)
    except ValueError as exc:
        return 422, {"error": "invalid_result", "detail": str(exc)}

    fingerprint = hashlib.sha256(body).hexdigest()
    test_id = result.get("assessment_id")
    storage_key = f"{test_id}:{result['candidate_id']}" if test_id else result["candidate_id"]
    with lock:
        # Reuse an existing sync-created row when it already represents this
        # same test/candidate pair; otherwise keep assessments separate.
        existing_by_candidate = candidates.get(result["candidate_id"])
        if (
            existing_by_candidate
            and str(existing_by_candidate.get("assessment_id", "")) == str(test_id or "")
        ):
            storage_key = result["candidate_id"]
        if fingerprint in seen_events:
            return 200, {"status": "duplicate_ignored", "event_id": fingerprint}
        seen_events.add(fingerprint)
        existing = candidates.get(storage_key, {})
        # Preserve fields previously populated by the ATS sync when callback
        # payloads omit optional candidate metadata.
        merged = {**existing, **{k: v for k, v in result.items() if v is not None}}
        merged["event_id"] = fingerprint
        candidates[storage_key] = merged
    return 200, {
        "status": "accepted",
        "candidate_id": result["candidate_id"],
        "assessment_id": test_id,
        "event_id": fingerprint,
    }
