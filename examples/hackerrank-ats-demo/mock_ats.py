"""Local mock ATS receiver for the HackerRank assessment integration demo.

Run with: python examples/hackerrank-ats-demo/mock_ats.py
Expose port 8090 through a public HTTPS tunnel when registering the webhook
with an IntegrationHub instance that enforces public webhook destinations.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

SIGNING_SECRET = os.environ.get("ATS_WEBHOOK_SECRET", "")
HOST = os.environ.get("ATS_HOST", "127.0.0.1")
PORT = int(os.environ.get("ATS_PORT", "8090"))
_lock = threading.Lock()
_seen_events: set[str] = set()
_candidates: dict[str, dict[str, Any]] = {}


def _valid_signature(body: bytes, supplied: str) -> bool:
    if not SIGNING_SECRET or not supplied:
        return False
    expected = hmac.new(
        SIGNING_SECRET.encode("utf-8"), body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, supplied)


class Handler(BaseHTTPRequestHandler):
    server_version = "MockATS/1.0"

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send(200, {"status": "ok"})
            return
        if self.path == "/candidates":
            with _lock:
                candidates = list(_candidates.values())
            self._send(200, {"count": len(candidates), "items": candidates})
            return
        self._send(404, {"error": "not_found"})

    def do_POST(self) -> None:
        if self.path != "/webhooks/assessments":
            self._send(404, {"error": "not_found"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > 1_048_576:
            self._send(413, {"error": "invalid_body_size"})
            return
        body = self.rfile.read(length)
        signature = self.headers.get("X-IntegrationHub-Signature", "")
        if not _valid_signature(body, signature):
            self._send(401, {"error": "invalid_signature"})
            return
        try:
            event = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send(400, {"error": "invalid_json"})
            return

        event_id = self.headers.get("X-IntegrationHub-Event-ID", "")
        if not event_id:
            self._send(400, {"error": "missing_event_id"})
            return
        data = event.get("payload", event)
        candidate_id = str(data.get("candidate_id", "")).strip()
        if not candidate_id:
            self._send(422, {"error": "missing_candidate_id"})
            return

        with _lock:
            if event_id in _seen_events:
                self._send(200, {"status": "duplicate_ignored", "event_id": event_id})
                return
            _seen_events.add(event_id)
            _candidates[candidate_id] = {
                "candidate_id": candidate_id,
                "candidate_email": data.get("candidate_email"),
                "assessment_id": data.get("assessment_id"),
                "assessment_status": data.get("assessment_status"),
                "score": data.get("score"),
                "event_id": event_id,
            }
        self._send(200, {"status": "accepted", "candidate_id": candidate_id})

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[mock-ats] {self.address_string()} - {fmt % args}")


if __name__ == "__main__":
    if not SIGNING_SECRET:
        raise SystemExit("Set ATS_WEBHOOK_SECRET to the signing secret shown when creating the IntegrationHub webhook.")
    print(f"Mock ATS listening on http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
