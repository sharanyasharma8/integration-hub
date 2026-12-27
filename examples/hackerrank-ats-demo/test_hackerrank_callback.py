"""Tests for the direct HackerRank result callback endpoint."""
from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import mock_ats  # noqa: E402


class HackerRankCallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), mock_ats.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/webhooks/hackerrank/results"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        self.db_path = Path(self._temporary_directory.name) / "ats.sqlite3"
        mock_ats.configure_storage(self.db_path)
        os.environ["HACKERRANK_WEBHOOK_TOKEN"] = "callback-secret"
        os.environ.pop("HACKERRANK_WEBHOOK_USERNAME", None)
        os.environ.pop("HACKERRANK_WEBHOOK_PASSWORD", None)
        mock_ats._seen_events.clear()
        mock_ats._candidates.clear()

    def tearDown(self) -> None:
        for key in ("HACKERRANK_WEBHOOK_TOKEN", "HACKERRANK_WEBHOOK_USERNAME", "HACKERRANK_WEBHOOK_PASSWORD"):
            os.environ.pop(key, None)
        self._temporary_directory.cleanup()

    def post(self, payload: object, authorization: str | None = None) -> tuple[int, dict]:
        body = json.dumps(payload, sort_keys=True).encode()
        headers = {"Content-Type": "application/json"}
        if authorization is not None:
            headers["Authorization"] = authorization
        request = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def sample(self, score: int = 88) -> dict:
        return {
            "data": {
                "id": "hr-candidate-17",
                "email": "jordan@example.test",
                "full_name": "Jordan Patel",
                "status": 7,
                "score": score,
                "percentage_score": 88.0,
                "test": {"id": 412345, "name": "Backend Screen"},
                "code_quality_grade": "A",
            }
        }

    def test_accepts_bearer_authenticated_report_and_updates_dashboard_record(self) -> None:
        status, response = self.post(self.sample(), "Bearer callback-secret")
        self.assertEqual(status, 200)
        self.assertEqual(response["status"], "accepted")
        record = mock_ats._candidates["412345:hr-candidate-17"]
        self.assertEqual(record["candidate_name"], "Jordan Patel")
        self.assertEqual(record["assessment_status"], "completed")
        self.assertEqual(record["score"], 88)
        self.assertEqual(record["report_summary"]["code_quality_grade"], "A")

    def test_accepts_basic_authentication(self) -> None:
        os.environ.pop("HACKERRANK_WEBHOOK_TOKEN", None)
        os.environ["HACKERRANK_WEBHOOK_USERNAME"] = "ats"
        os.environ["HACKERRANK_WEBHOOK_PASSWORD"] = "secret"
        value = base64.b64encode(b"ats:secret").decode()
        status, _ = self.post(self.sample(), f"Basic {value}")
        self.assertEqual(status, 200)

    def test_rejects_missing_or_invalid_authentication(self) -> None:
        status, response = self.post(self.sample(), "Bearer wrong")
        self.assertEqual(status, 401)
        self.assertEqual(response["error"], "invalid_authentication")
        self.assertEqual(mock_ats._candidates, {})

    def test_reports_missing_auth_configuration(self) -> None:
        os.environ.pop("HACKERRANK_WEBHOOK_TOKEN", None)
        status, response = self.post(self.sample(), "Bearer callback-secret")
        self.assertEqual(status, 503)
        self.assertEqual(response["error"], "callback_authentication_not_configured")

    def test_duplicate_delivery_is_idempotent(self) -> None:
        first_status, first = self.post(self.sample(), "Bearer callback-secret")
        second_status, second = self.post(self.sample(), "Bearer callback-secret")
        self.assertEqual((first_status, second_status), (200, 200))
        self.assertEqual(first["status"], "accepted")
        self.assertEqual(second["status"], "duplicate_ignored")
        self.assertEqual(len(mock_ats._seen_events), 1)

    def test_callback_updates_existing_synced_candidate_row(self) -> None:
        mock_ats._candidates["hr-candidate-17"] = {
            "candidate_id": "hr-candidate-17",
            "candidate_name": "Jordan Patel",
            "assessment_id": "412345",
            "assessment_status": "completed_pending_report",
            "score": None,
        }
        status, _ = self.post(self.sample(95), "Bearer callback-secret")
        self.assertEqual(status, 200)
        self.assertEqual(mock_ats._candidates["hr-candidate-17"]["score"], 95)
        self.assertNotIn("412345:hr-candidate-17", mock_ats._candidates)

    def test_callback_record_survives_store_reopen(self) -> None:
        status, _ = self.post(self.sample(), "Bearer callback-secret")
        self.assertEqual(status, 200)

        mock_ats.configure_storage(self.db_path)

        record = mock_ats._candidates["412345:hr-candidate-17"]
        self.assertEqual(record["candidate_name"], "Jordan Patel")
        self.assertEqual(record["score"], 88)
        self.assertEqual(len(mock_ats._seen_events), 1)

    def test_later_result_update_replaces_score_without_duplicate_loss(self) -> None:
        self.post(self.sample(70), "Bearer callback-secret")
        status, response = self.post(self.sample(92), "Bearer callback-secret")
        self.assertEqual(status, 200)
        self.assertEqual(response["status"], "accepted")
        self.assertEqual(mock_ats._candidates["412345:hr-candidate-17"]["score"], 92)

    def test_rejects_malformed_and_unidentifiable_payloads(self) -> None:
        status, response = self.post({"data": []}, "Bearer callback-secret")
        self.assertEqual(status, 422)
        self.assertEqual(response["error"], "invalid_result")

    def test_callback_without_status_is_treated_as_report_ready(self) -> None:
        payload = {"id": "candidate-2", "test_id": 99, "email": "a@example.test", "score": 75}
        status, _ = self.post(payload, "Bearer callback-secret")
        self.assertEqual(status, 200)
        self.assertEqual(mock_ats._candidates["99:candidate-2"]["assessment_status"], "completed")


if __name__ == "__main__":
    unittest.main()
