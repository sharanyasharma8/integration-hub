"""End-to-end tests for the mock ATS webhook receiver."""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

MODULE_PATH = Path(__file__).with_name("mock_ats.py")
if str(MODULE_PATH.parent) not in sys.path:
    sys.path.insert(0, str(MODULE_PATH.parent))
SPEC = importlib.util.spec_from_file_location("mock_ats_demo", MODULE_PATH)
mock_ats = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(mock_ats)


class MockATSReceiverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), mock_ats.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        self.db_path = Path(self._temporary_directory.name) / "ats.sqlite3"
        mock_ats.configure_storage(self.db_path)
        mock_ats.SIGNING_SECRET = "test-signing-secret"
        mock_ats._seen_events.clear()
        mock_ats._candidates.clear()

    def tearDown(self) -> None:
        self._temporary_directory.cleanup()

    def post_event(self, event_id: str, signature: str | None = None) -> tuple[int, dict]:
        body = json.dumps(
            {
                "candidate_id": "candidate-42",
                "candidate_name": "Jordan Patel",
                "candidate_email": "candidate@example.test",
                "assessment_id": "assessment-9",
                "assessment_name": "Backend Screen",
                "assessment_status": "completed",
                "score": 91,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        supplied = signature or mock_ats.hmac.new(
            mock_ats.SIGNING_SECRET.encode(), body, mock_ats.hashlib.sha256
        ).hexdigest()
        request = urllib.request.Request(
            f"{self.base_url}/webhooks/assessments",
            data=body,
            headers={
                "Content-Type": "application/json",
                "X-IntegrationHub-Signature": supplied,
                "X-IntegrationHub-Event-ID": event_id,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_seed_demo_data_creates_synthetic_dashboard_rows(self) -> None:
        mock_ats.seed_demo_data()
        self.assertEqual(len(mock_ats._candidates), 4)
        self.assertEqual(
            mock_ats._candidates["demo-1042"]["candidate_name"],
            "Avery Chen",
        )
        self.assertEqual(
            mock_ats._candidates["demo-1042"]["assessment_status"],
            "completed",
        )

    def test_dashboard_is_served(self) -> None:
        with urllib.request.urlopen(f"{self.base_url}/", timeout=3) as response:
            self.assertEqual(response.status, 200)
            self.assertIn("text/html", response.headers.get("Content-Type", ""))
            page = response.read().decode()
        self.assertIn("Assessment inbox", page)
        self.assertIn('fetch("/candidates"', page)

    def test_rejects_invalid_signature(self) -> None:
        status, payload = self.post_event("evt-invalid", signature="bad")
        self.assertEqual(status, 401)
        self.assertEqual(payload["error"], "invalid_signature")
        self.assertEqual(mock_ats._candidates, {})

    def test_accepts_signed_assessment_and_updates_candidate(self) -> None:
        status, payload = self.post_event("evt-1")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "accepted")
        self.assertEqual(mock_ats._candidates["candidate-42"]["score"], 91)
        self.assertEqual(mock_ats._candidates["candidate-42"]["candidate_name"], "Jordan Patel")
        self.assertEqual(mock_ats._candidates["candidate-42"]["assessment_name"], "Backend Screen")

    def test_candidate_record_and_event_id_survive_store_reopen(self) -> None:
        status, payload = self.post_event("evt-persisted")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "accepted")

        mock_ats.configure_storage(self.db_path)

        self.assertEqual(mock_ats._candidates["candidate-42"]["score"], 91)
        self.assertIn("evt-persisted", mock_ats._seen_events)
        duplicate_status, duplicate = self.post_event("evt-persisted")
        self.assertEqual(duplicate_status, 200)
        self.assertEqual(duplicate["status"], "duplicate_ignored")

    def test_duplicate_event_is_acknowledged_without_reapplying(self) -> None:
        first_status, first = self.post_event("evt-duplicate")
        second_status, second = self.post_event("evt-duplicate")
        self.assertEqual(first_status, 200)
        self.assertEqual(second_status, 200)
        self.assertEqual(first["status"], "accepted")
        self.assertEqual(second["status"], "duplicate_ignored")
        self.assertEqual(len(mock_ats._seen_events), 1)


if __name__ == "__main__":
    unittest.main()
