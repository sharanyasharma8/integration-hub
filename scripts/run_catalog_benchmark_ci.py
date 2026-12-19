#!/usr/bin/env python3
"""Run a repeatable Alpha/Beta catalog benchmark in an isolated CI database."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import delete

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.database import SessionLocal  # noqa: E402
from app.models.user import User  # noqa: E402
from scripts.benchmark_catalog_ingestion import run_benchmark  # noqa: E402
from scripts.setup_catalog_demo import setup_demo_catalog  # noqa: E402


def _wait_for_api(api_url: str, process: subprocess.Popen[Any], timeout: float = 30.0) -> None:
    """Wait for Uvicorn readiness without leaking request credentials."""
    deadline = time.monotonic() + timeout
    with httpx.Client(timeout=2.0, trust_env=False) as client:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("Local API process exited before becoming ready.")
            try:
                response = client.get(f"{api_url}/openapi.json")
                if response.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
    raise TimeoutError("Local API did not become ready within the configured timeout.")


def _register_benchmark_owner(api_url: str) -> tuple[str, str]:
    """Create an isolated short-lived account and return only its ID/token."""
    email = f"catalog-benchmark-{uuid.uuid4().hex}@example.com"
    password = f"CI-Benchmark-{secrets.token_urlsafe(24)}"
    with httpx.Client(timeout=5.0, trust_env=False) as client:
        response = client.post(
            f"{api_url}/api/v1/auth/register",
            json={
                "email": email,
                "password": password,
                "full_name": "Catalog Benchmark Runner",
            },
        )
    if response.status_code != 201:
        try:
            error_payload = response.json()
        except ValueError:
            error_payload = {}
        detail = error_payload.get("detail") if isinstance(error_payload, dict) else None
        safe_errors = []
        if isinstance(detail, list):
            for item in detail:
                if isinstance(item, dict):
                    safe_errors.append(
                        {
                            "loc": item.get("loc"),
                            "msg": item.get("msg"),
                            "type": item.get("type"),
                        }
                    )
        raise RuntimeError(
            f"Local benchmark account registration failed with HTTP "
            f"{response.status_code}; validation={safe_errors!r}."
        )
    payload = response.json()
    owner_id = payload.get("user", {}).get("id")
    access_token = payload.get("tokens", {}).get("access_token")
    if not isinstance(owner_id, str) or not isinstance(access_token, str):
        raise RuntimeError("Local benchmark registration returned an invalid response.")
    return owner_id, access_token


def _delete_benchmark_owner(owner_id: str | None) -> None:
    """Delete the temporary owner and its cascaded test data."""
    if not owner_id:
        return
    db = SessionLocal()
    try:
        db.execute(delete(User).where(User.id == uuid.UUID(owner_id)))
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _render_summary(report: dict[str, Any]) -> str:
    lines = [
        "# IntegrationHub CI catalog simulator benchmark",
        "",
        "- Evidence: GitHub-hosted CI runner with local Alpha/Beta simulators.",
        "- Production traffic: no.",
        "- API processes: 1.",
        "- RQ workers: 0 (catalog sync is invoked synchronously over the API).",
        "",
        "| Partner | Requests | Client concurrency | API p50 ms | API p95 ms | Success records/s | Quarantine rate | HTTP failures |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for item in report["results"]:
        workload = item["workload"]
        summary = item["summary"]
        latency = summary["api_latency_ms"]
        records = summary["records"]
        lines.append(
            "| {partner} | {requests} | {concurrency} | {p50} | {p95} | {throughput} | {quarantine} | {failures} |".format(
                partner=workload["partner_type"],
                requests=workload["requests"],
                concurrency=workload["client_concurrency"],
                p50=round(latency["p50"], 2) if latency["p50"] is not None else "n/a",
                p95=round(latency["p95"], 2) if latency["p95"] is not None else "n/a",
                throughput=(
                    round(records["successful_per_second"], 2)
                    if records["successful_per_second"] is not None
                    else "n/a"
                ),
                quarantine=(
                    round(records["quarantine_rate"], 4)
                    if records["quarantine_rate"] is not None
                    else "n/a"
                ),
                failures=summary["http_failures"],
            )
        )
    lines.extend(["", "## Limitations", ""])
    lines.extend(f"- {item}" for item in report["limitations"])
    lines.append("")
    return "\n".join(lines)


def _validate_successful_summary(
    summary: dict[str, Any],
    *,
    requested_runs: int,
    records_per_payload: int = 3,
) -> None:
    """Fail the CI benchmark when a normal simulator sync is not fully accepted."""
    expected_records = requested_runs * records_per_payload
    records = summary.get("records") or {}
    observed = {
        "http_failures": summary.get("http_failures", 0),
        "failed_runs": summary.get("failed_runs", 0),
        "completed_with_errors_runs": summary.get("completed_with_errors_runs", 0),
        "received_records": records.get("received", 0),
        "successful_records": records.get("successful", 0),
        "rejected_records": records.get("rejected_quarantined", 0),
        "failed_records": records.get("failed", 0),
    }
    expected = {
        "http_failures": 0,
        "failed_runs": 0,
        "completed_with_errors_runs": 0,
        "received_records": expected_records,
        "successful_records": expected_records,
        "rejected_records": 0,
        "failed_records": 0,
    }
    if observed != expected:
        raise RuntimeError(
            "Normal Alpha/Beta simulator workload did not meet the acceptance "
            f"gate; expected={expected!r}, observed={observed!r}."
        )


def run_ci_benchmark(output_dir: Path, port: int = 8765) -> dict[str, Any]:
    """Start local simulators, benchmark both adapters, and remove temporary data."""
    api_url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env.update(
        {
            "ENVIRONMENT": "development",
            "PARTNER_SIMULATORS_ENABLED": "true",
            "PARTNER_ALPHA_CATALOG_URL": f"{api_url}/demo/partners/alpha/catalog",
            "PARTNER_BETA_CATALOG_URL": f"{api_url}/demo/partners/beta/catalog",
        }
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--workers",
            "1",
        ],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )
    owner_ids: list[str] = []
    adapter_accounts: dict[str, tuple[str, str]] = {}
    results: list[dict[str, Any]] = []
    try:
        _wait_for_api(api_url, process)

        # Fixed before observations: adapter x (10,1) and (20,4).
        workload_matrix = [
            ("alpha", 10, 1, False),
            ("alpha", 20, 4, True),
            ("beta", 10, 1, False),
            ("beta", 20, 4, True),
        ]
        for index, (partner_type, requests, concurrency, diagnostics) in enumerate(
            workload_matrix,
            start=1,
        ):
            # The domain permits one partner connection per Integration.
            # Use a distinct temporary owner/Integration for Alpha and Beta.
            if partner_type not in adapter_accounts:
                owner_id, access_token = _register_benchmark_owner(api_url)
                owner_ids.append(owner_id)
                adapter_accounts[partner_type] = (owner_id, access_token)
            _, access_token = adapter_accounts[partner_type]
            demo = setup_demo_catalog(
                api_url=api_url,
                access_token=access_token,
                partner_type=partner_type,
            )
            report_path = output_dir / (
                f"{index:02d}_{partner_type}_{requests}_requests_"
                f"{concurrency}_clients.json"
            )
            report = run_benchmark(
                api_url=api_url,
                access_token=access_token,
                integration_id=demo["integration"]["id"],
                merchant_id=demo["merchant"]["id"],
                store_id=demo["store"]["id"],
                partner_type=partner_type,
                requests=requests,
                concurrency=concurrency,
                output=report_path,
                api_worker_count=1,
                api_pid=process.pid,
                include_db_diagnostics=diagnostics,
            )
            _validate_successful_summary(
                report["summary"],
                requested_runs=requests,
            )
            results.append(
                {
                    "workload": {
                        "partner_type": partner_type,
                        "requests": requests,
                        "client_concurrency": concurrency,
                    },
                    "report_file": report_path.name,
                    "summary": report["summary"],
                    "api_process_observations": report.get("api_process_observations"),
                    "database_diagnostics": report.get("database_diagnostics"),
                }
            )

        combined = {
            "evidence_type": "github-hosted CI local simulator benchmark",
            "production_traffic": False,
            "run_date_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "api_process_count": 1,
            "rq_worker_count": 0,
            "host": {
                "python": sys.version.split()[0],
                "platform": sys.platform,
                "cpu_count": os.cpu_count(),
            },
            "workload_matrix": [
                {
                    "partner_type": partner,
                    "requests": requests,
                    "client_concurrency": concurrency,
                }
                for partner, requests, concurrency, _ in workload_matrix
            ],
            "results": results,
            "limitations": [
                "Alpha/Beta deterministic local simulators only; no live partner traffic.",
                "Measurements are from a GitHub-hosted runner, not a developer workstation or production host.",
                "The API sync endpoint executes synchronously; client concurrency is not RQ worker throughput.",
                "PostgreSQL EXPLAIN ANALYZE results describe only the isolated CI database and its small benchmark dataset.",
                "API RSS and CPU values are before/after /proc samples, not peak resource measurements.",
                "No production-scale capacity or service-level objective is inferred.",
            ],
        }
        (output_dir / "summary.json").write_text(
            json.dumps(combined, indent=2, sort_keys=True, default=str),
            encoding="utf-8",
        )
        (output_dir / "summary.md").write_text(
            _render_summary(combined),
            encoding="utf-8",
        )
        return combined
    finally:
        try:
            for owner_id in owner_ids:
                _delete_benchmark_owner(owner_id)
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the fixed Alpha/Beta simulator workload matrix in CI."
    )
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/catalog-benchmark"))
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be between 1024 and 65535")
    try:
        report = run_ci_benchmark(args.output_dir, args.port)
    except Exception as exc:
        print(
            f"Catalog CI benchmark failed: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(report["results"], indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
