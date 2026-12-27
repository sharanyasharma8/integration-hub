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
from pathlib import Path
from typing import Any

from ats_storage import PersistentCandidateRecords, PersistentEventIDs, SQLiteATSStore

SIGNING_SECRET = os.environ.get("ATS_WEBHOOK_SECRET", "")
HOST = os.environ.get("ATS_HOST", "0.0.0.0")
PORT = int(os.environ.get("ATS_PORT", "8090"))
SEED_DEMO_DATA = os.environ.get("ATS_DEMO_SEED", "").lower() in {"1", "true", "yes"}
DEFAULT_DB_PATH = os.environ.get(
    "ATS_DB_PATH",
    str(Path.home() / ".cache" / "integration-hub" / "hackerrank-ats-demo.sqlite3"),
)
_lock = threading.Lock()
_storage = SQLiteATSStore(DEFAULT_DB_PATH)
_candidates = PersistentCandidateRecords(_storage)
_seen_events = PersistentEventIDs(_storage)


def configure_storage(path: str | Path) -> None:
    """Reopen the local ATS database. Used by tests to isolate their state."""
    global _storage, _candidates, _seen_events
    replacement = SQLiteATSStore(path)
    with _lock:
        _storage = replacement
        _candidates = PersistentCandidateRecords(_storage)
        _seen_events = PersistentEventIDs(_storage)


def seed_demo_data() -> None:
    """Load synthetic records so the dashboard can be previewed without API credentials."""
    samples = [
        ("demo-1042", "Avery Chen", "avery.chen@example.test", "assessment-backend", "completed", 91.0),
        ("demo-1043", "Jordan Patel", "jordan.patel@example.test", "assessment-backend", "completed", 84.5),
        ("demo-1044", "Morgan Lee", "morgan.lee@example.test", "assessment-platform", "in_progress", None),
        ("demo-1045", "Sam Rivera", "sam.rivera@example.test", "assessment-platform", "invited", None),
    ]
    with _lock:
        for candidate_id, name, email, assessment_id, status, score in samples:
            _candidates[candidate_id] = {
                "candidate_id": candidate_id,
                "candidate_name": name,
                "candidate_email": email,
                "assessment_id": assessment_id,
                "assessment_status": status,
                "score": score,
                "event_id": f"demo-event-{candidate_id}",
            }


def _valid_signature(body: bytes, supplied: str) -> bool:
    if not SIGNING_SECRET or not supplied:
        return False
    expected = hmac.new(
        SIGNING_SECRET.encode("utf-8"), body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, supplied)



DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#101827"><title>Talent Ops · Assessment Inbox</title>
<style>
:root{color-scheme:dark;--bg:#0b1220;--panel:#121d2e;--line:#25334a;--muted:#91a2bb;--text:#edf3fc;--accent:#8db8ff;--green:#78d6ae;--amber:#f1c77a}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 80% -20%,#1d3658 0,transparent 45%),var(--bg);color:var(--text);font:14px/1.5 Inter,ui-sans-serif,system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
.shell{max-width:1120px;margin:0 auto;padding:38px 24px 64px}.top{display:flex;justify-content:space-between;align-items:center;gap:18px;margin-bottom:34px}.brand{display:flex;align-items:center;gap:12px}.mark{width:38px;height:38px;border-radius:12px;background:linear-gradient(145deg,#91bbff,#647ee8);display:grid;place-items:center;color:#101827;font-weight:900;font-size:17px}.eyebrow{color:var(--accent);font-size:11px;font-weight:700;letter-spacing:.14em;text-transform:uppercase}.brand h1{font-size:16px;margin:2px 0 0}.live{color:var(--green);font-size:12px;display:flex;align-items:center;gap:8px}.live:before{content:"";width:7px;height:7px;border-radius:50%;background:var(--green);box-shadow:0 0 12px var(--green)}
.intro{margin-bottom:26px}.intro h2{font-size:clamp(25px,4vw,34px);letter-spacing:-.04em;margin:0 0 7px}.intro p{color:var(--muted);margin:0}.stats{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px;margin-bottom:22px}.stat,.panel{background:linear-gradient(145deg,rgba(20,33,52,.96),rgba(15,25,41,.96));border:1px solid var(--line);border-radius:16px}.stat{padding:18px 20px}.stat span{color:var(--muted);font-size:12px}.stat strong{display:block;font-size:27px;letter-spacing:-.04em;margin-top:7px}.toolbar{display:flex;justify-content:space-between;align-items:center;gap:14px;padding:17px 19px;border-bottom:1px solid var(--line)}.toolbar h3{font-size:14px;margin:0}.toolbar small{color:var(--muted)}input{background:#0c1626;border:1px solid var(--line);border-radius:9px;color:var(--text);padding:10px 12px;min-width:220px;outline:none}input:focus{border-color:var(--accent)}.table-wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;text-align:left;white-space:nowrap}th{font-size:10px;text-transform:uppercase;letter-spacing:.1em;color:var(--muted);font-weight:650;padding:13px 19px}td{padding:15px 19px;border-top:1px solid rgba(37,51,74,.75)}tbody tr:hover{background:rgba(141,184,255,.035)}.candidate{font-weight:650}.sub{display:block;color:var(--muted);font-size:12px;font-weight:400}.pill{display:inline-flex;padding:4px 9px;border-radius:99px;background:#1d3441;color:var(--green);font-size:11px}.score{font-variant-numeric:tabular-nums;font-weight:700}.empty{padding:44px 20px;text-align:center;color:var(--muted)}.foot{display:flex;justify-content:space-between;gap:16px;margin-top:14px;color:var(--muted);font-size:11px}.error{color:var(--amber)}@media(max-width:650px){.shell{padding:24px 14px 44px}.stats{gap:8px}.stat{padding:13px}.stat strong{font-size:22px}.toolbar{align-items:flex-start;flex-direction:column}input{width:100%;min-width:0}.top{margin-bottom:25px}}
</style></head>
<body><main class="shell">
<header class="top"><div class="brand"><div class="mark">T</div><div><div class="eyebrow">Talent operations</div><h1>Assessment inbox</h1></div></div><div class="live" id="connection">Connecting</div></header>
<section class="intro"><h2>Candidate assessments</h2><p>Assessment outcomes delivered from your hiring platform, in one place.</p></section>
<section class="stats" aria-label="Assessment summary"><div class="stat"><span>Total candidates</span><strong id="total">—</strong></div><div class="stat"><span>Completed</span><strong id="completed">—</strong></div><div class="stat"><span>Average score</span><strong id="average">—</strong></div></section>
<section class="panel"><div class="toolbar"><div><h3>Recent candidate activity</h3><small id="updated">Waiting for first sync</small></div><input id="search" type="search" placeholder="Search candidates or assessment…" aria-label="Search candidates"></div>
<div class="table-wrap"><table><thead><tr><th>Candidate</th><th>Assessment</th><th>Status</th><th>Score</th><th>Event ID</th></tr></thead><tbody id="rows"><tr><td colspan="5" class="empty">Waiting for assessment events…</td></tr></tbody></table></div></section>
<div class="foot"><span>Local demo · Synthetic candidate data only</span><span>Auto-refresh every 5 seconds</span></div>
</main>
<script>
const $=id=>document.getElementById(id);let candidates=[];
function cell(value,cls){const td=document.createElement("td");td.textContent=value??"—";if(cls)td.className=cls;return td}
function render(){const q=$("search").value.trim().toLowerCase();const rows=candidates.filter(c=>[c.candidate_name,c.candidate_id,c.candidate_email,c.assessment_id,c.assessment_status,c.event_id].some(v=>String(v??"").toLowerCase().includes(q)));$("rows").replaceChildren();if(!rows.length){const tr=document.createElement("tr"),td=cell(candidates.length?"No matching candidates":"Waiting for assessment events…","empty");td.colSpan=5;tr.append(td);$("rows").append(tr);return}for(const c of rows){const tr=document.createElement("tr"),who=cell(c.candidate_name||c.candidate_id,"candidate"),email=document.createElement("span");email.className="sub";email.textContent=c.candidate_email??"";who.append(email);tr.append(who,cell(c.assessment_id),cell(c.assessment_status??"unknown","pill"),cell(c.score==null?"—":Number(c.score).toFixed(1),"score"),cell(c.event_id));$("rows").append(tr)}}
async function refresh(){try{const response=await fetch("/candidates",{cache:"no-store"});if(!response.ok)throw Error("HTTP "+response.status);const data=await response.json();candidates=data.items??[];$("total").textContent=data.count??candidates.length;const done=candidates.filter(c=>c.assessment_status==="completed");$("completed").textContent=done.length;const scores=done.map(c=>Number(c.score)).filter(Number.isFinite);$("average").textContent=scores.length?(scores.reduce((a,b)=>a+b,0)/scores.length).toFixed(1):"—";$("connection").textContent="Live · Connected";$("connection").classList.remove("error");$("updated").textContent="Last synced "+new Date().toLocaleTimeString();render()}catch(error){$("connection").textContent="Connection issue";$("connection").classList.add("error")}}
$("search").addEventListener("input",render);refresh();setInterval(refresh,5000);
</script></body></html>"""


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
        if self.path == "/":
            body = DASHBOARD_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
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
        if self.path == "/webhooks/hackerrank/results":
            from hackerrank_callback import process_result_callback

            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 1_048_576:
                self._send(413, {"error": "invalid_body_size"})
                return
            body = self.rfile.read(length)
            status, payload = process_result_callback(
                body,
                self.headers,
                candidates=_candidates,
                seen_events=_seen_events,
                lock=_lock,
            )
            self._send(status, payload)
            return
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
                "candidate_name": data.get("candidate_name") or data.get("full_name"),
                "candidate_email": data.get("candidate_email"),
                "assessment_id": data.get("assessment_id"),
                "assessment_name": data.get("assessment_name"),
                "assessment_status": data.get("assessment_status"),
                "score": data.get("score"),
                "event_id": event_id,
            }
        self._send(200, {"status": "accepted", "candidate_id": candidate_id})

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[mock-ats] {self.address_string()} - {fmt % args}")


if __name__ == "__main__":
    if not SIGNING_SECRET and not SEED_DEMO_DATA:
        raise SystemExit("Set ATS_WEBHOOK_SECRET for webhook delivery, or ATS_DEMO_SEED=1 for a dashboard-only preview.")
    if SEED_DEMO_DATA:
        seed_demo_data()
        print("Loaded synthetic dashboard records (ATS_DEMO_SEED=1).")
    print(f"Mock ATS listening on http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
