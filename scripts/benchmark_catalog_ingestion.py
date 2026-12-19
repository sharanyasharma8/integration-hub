#!/usr/bin/env python3
"""Benchmark catalog ingestion through the local Alpha/Beta partner simulators.

This tool is intentionally restricted to loopback API URLs. It records local
simulator behaviour and must not be used to make production-capacity claims.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import statistics
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx


def _validate_local_api_url(value: str) -> str:
    """Reject remote origins before any bearer token can be sent."""
    try:
        parsed = urlsplit(value.strip())
        hostname = parsed.hostname
        _ = parsed.port
    except (AttributeError, ValueError) as exc:
        raise ValueError("api_url must be a valid loopback URL") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or hostname not in {"localhost", "127.0.0.1", "::1"}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise ValueError("api_url must use localhost, 127.0.0.1 or ::1 with no path or credentials")
    return value.rstrip("/")


def _percentile(values: list[float], percentile: float) -> float | None:
    """Return a linearly interpolated percentile without requiring NumPy."""
    if not values:
        return None
    if not 0 <= percentile <= 100:
        raise ValueError("percentile must be between 0 and 100")
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile / 100
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * weight


def _integer(payload: dict[str, Any], key: str) -> int:
    value = payload.get(key, 0)
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _sync_once(
    client: httpx.Client,
    api_url: str,
    integration_id: str,
    index: int,
    key_prefix: str,
) -> dict[str, Any]:
    idempotency_key = f"{key_prefix}-{index}-{uuid.uuid4().hex}"
    started = time.perf_counter()
    try:
        response = client.post(
            f"{api_url}/api/v1/integrations/{integration_id}/catalog/sync",
            headers={"Idempotency-Key": idempotency_key},
        )
        elapsed_ms = (time.perf_counter() - started) * 1000
        if response.status_code != 200:
            return {
                "index": index,
                "duration_ms": elapsed_ms,
                "http_status": response.status_code,
                "error": "http_error",
            }
        try:
            payload = response.json()
        except ValueError:
            return {
                "index": index,
                "duration_ms": elapsed_ms,
                "http_status": response.status_code,
                "error": "invalid_json_response",
            }
        if not isinstance(payload, dict):
            return {
                "index": index,
                "duration_ms": elapsed_ms,
                "http_status": response.status_code,
                "error": "invalid_response_shape",
            }
        error_info = payload.get("error_info") or {}
        return {
            "index": index,
            "duration_ms": elapsed_ms,
            "http_status": response.status_code,
            "run_id": payload.get("id"),
            "status": payload.get("status"),
            "received_record_count": _integer(payload, "received_record_count"),
            "successful_record_count": _integer(payload, "successful_record_count"),
            "rejected_record_count": _integer(payload, "rejected_record_count"),
            "skipped_record_count": _integer(payload, "skipped_record_count"),
            "failed_record_count": _integer(payload, "failed_record_count"),
            "retry_count": _integer(error_info, "retry_count")
            if isinstance(error_info, dict)
            else 0,
        }
    except httpx.HTTPError as exc:
        return {
            "index": index,
            "duration_ms": (time.perf_counter() - started) * 1000,
            "http_status": None,
            "error": type(exc).__name__,
        }


def _configure_connection(
    client: httpx.Client,
    api_url: str,
    integration_id: str,
    merchant_id: str,
    store_id: str,
    partner_type: str,
) -> None:
    response = client.put(
        f"{api_url}/api/v1/integrations/{integration_id}/catalog-connection",
        json={
            "merchant_id": merchant_id,
            "store_id": store_id,
            "partner_type": partner_type,
            "is_enabled": True,
        },
    )
    if response.status_code != 200:
        raise RuntimeError(
            f"Catalog connection setup failed with HTTP {response.status_code}; "
            "response body omitted."
        )


def _summarize(
    results: list[dict[str, Any]],
    elapsed_seconds: float,
    *,
    partner_type: str,
    concurrency: int,
) -> dict[str, Any]:
    latencies = [
        float(item["duration_ms"])
        for item in results
        if isinstance(item.get("duration_ms"), (int, float))
    ]
    received = sum(_integer(item, "received_record_count") for item in results)
    successful = sum(_integer(item, "successful_record_count") for item in results)
    rejected = sum(_integer(item, "rejected_record_count") for item in results)
    skipped = sum(_integer(item, "skipped_record_count") for item in results)
    failed_records = sum(_integer(item, "failed_record_count") for item in results)
    retry_count = sum(_integer(item, "retry_count") for item in results)
    http_failures = sum(item.get("http_status") != 200 for item in results)
    failed_runs = sum(item.get("status") == "failed" for item in results)
    degraded_runs = sum(item.get("status") == "completed_with_errors" for item in results)
    return {
        "partner_type": partner_type,
        "client_concurrency": concurrency,
        "requested_runs": len(results),
        "http_failures": http_failures,
        "failed_runs": failed_runs,
        "completed_with_errors_runs": degraded_runs,
        "total_elapsed_seconds": elapsed_seconds,
        "api_latency_ms": {
            "p50": _percentile(latencies, 50),
            "p95": _percentile(latencies, 95),
            "mean": statistics.fmean(latencies) if latencies else None,
            "max": max(latencies) if latencies else None,
        },
        "records": {
            "received": received,
            "successful": successful,
            "rejected_quarantined": rejected,
            "skipped": skipped,
            "failed": failed_records,
            "retry_count": retry_count,
            "received_per_second": received / elapsed_seconds if elapsed_seconds > 0 else None,
            "successful_per_second": successful / elapsed_seconds if elapsed_seconds > 0 else None,
            "quarantine_rate": rejected / received if received else None,
        },
        "limitations": [
            "Alpha/Beta local deterministic simulators only; no live partner traffic.",
            "Client concurrency measures concurrent API requests, not RQ worker count.",
            "This run does not inject process termination or measure lease-recovery duration.",
            "Use --include-db-diagnostics for read-only PostgreSQL EXPLAIN ANALYZE evidence.",
        ],
    }


def _database_diagnostics(integration_id: str) -> dict[str, Any]:
    """Collect read-only PostgreSQL version and query-plan evidence."""
    from sqlalchemy import text

    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        version = db.execute(text("SELECT version()")).scalar_one()
        queries = {
            "ingestion_runs_by_integration": """
                SELECT COUNT(*)
                FROM catalog_ingestion_runs
                WHERE integration_id = CAST(:integration_id AS uuid)
            """,
            "record_outcomes_by_integration": """
                SELECT record.outcome_status, COUNT(*)
                FROM catalog_ingestion_records AS record
                JOIN catalog_ingestion_runs AS run ON run.id = record.run_id
                WHERE run.integration_id = CAST(:integration_id AS uuid)
                GROUP BY record.outcome_status
            """,
            "products_by_integration": """
                SELECT COUNT(*)
                FROM catalog_products
                WHERE integration_id = CAST(:integration_id AS uuid)
            """,
        }
        plans: dict[str, Any] = {}
        for name, query in queries.items():
            plan = db.execute(
                text(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {query}"),
                {"integration_id": integration_id},
            ).scalar_one()
            plans[name] = plan
        return {"postgres_version": version, "query_plans": plans}
    finally:
        db.close()


def _memory_snapshot() -> dict[str, int | None]:
    """Best-effort host memory and this process' peak resident memory."""
    total_memory = None
    process_peak_rss = None
    try:
        page_size = os.sysconf("SC_PAGE_SIZE")
        page_count = os.sysconf("SC_PHYS_PAGES")
        total_memory = int(page_size * page_count)
    except (AttributeError, OSError, ValueError):
        pass
    try:
        import resource

        peak = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        process_peak_rss = peak if platform.system() == "Darwin" else peak * 1024
    except (ImportError, AttributeError, OSError, ValueError):
        pass
    return {
        "host_total_memory_bytes": total_memory,
        "benchmark_process_peak_rss_bytes": process_peak_rss,
    }


def _process_snapshot(pid: int | None) -> dict[str, float | int | None]:
    """Best-effort Linux process RSS and CPU-time snapshot for the API process."""
    if pid is None:
        return {"resident_memory_bytes": None, "cpu_seconds": None}
    proc_root = Path("/proc") / str(pid)
    try:
        status = (proc_root / "status").read_text(encoding="utf-8")
        rss_kb = None
        for line in status.splitlines():
            if line.startswith("VmRSS:"):
                rss_kb = int(line.split()[1])
                break
        stat = (proc_root / "stat").read_text(encoding="utf-8")
        fields = stat.rpartition(")")[2].split()
        clock_ticks = int(os.sysconf("SC_CLK_TCK"))
        cpu_ticks = int(fields[11]) + int(fields[12])
        return {
            "resident_memory_bytes": rss_kb * 1024 if rss_kb is not None else None,
            "cpu_seconds": cpu_ticks / clock_ticks if clock_ticks > 0 else None,
        }
    except (OSError, ValueError, IndexError, AttributeError):
        return {"resident_memory_bytes": None, "cpu_seconds": None}


def run_benchmark(
    *,
    api_url: str,
    access_token: str,
    integration_id: str,
    merchant_id: str,
    store_id: str,
    partner_type: str,
    requests: int,
    concurrency: int,
    output: Path,
    api_worker_count: int | None = None,
    rq_worker_count: int | None = None,
    api_pid: int | None = None,
    include_db_diagnostics: bool = False,
) -> dict[str, Any]:
    """Configure a local simulator connection and issue bounded sync requests."""
    local_url = _validate_local_api_url(api_url)
    for value, label in (
        (integration_id, "integration_id"),
        (merchant_id, "merchant_id"),
        (store_id, "store_id"),
    ):
        try:
            uuid.UUID(value)
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError(f"{label} must be a UUID") from exc
    if partner_type not in {"alpha", "beta"}:
        raise ValueError("partner_type must be alpha or beta")
    if isinstance(requests, bool) or not 1 <= requests <= 1000:
        raise ValueError("requests must be between 1 and 1000")
    if isinstance(concurrency, bool) or not 1 <= concurrency <= 32:
        raise ValueError("concurrency must be between 1 and 32")
    if not access_token.strip():
        raise ValueError("An access token is required through the environment.")
    for worker_count, label in (
        (api_worker_count, "api_worker_count"),
        (rq_worker_count, "rq_worker_count"),
    ):
        if worker_count is not None and (
            isinstance(worker_count, bool) or worker_count < 1
        ):
            raise ValueError(f"{label} must be a positive integer when supplied.")

    headers = {"Authorization": f"Bearer {access_token}"}
    timeout = httpx.Timeout(90.0, connect=5.0)
    key_prefix = f"local-benchmark-{uuid.uuid4().hex[:12]}"
    with httpx.Client(
        headers=headers,
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
    ) as client:
        _configure_connection(
            client, local_url, integration_id, merchant_id, store_id, partner_type
        )
        api_process_before = _process_snapshot(api_pid)
        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            results = list(
                executor.map(
                    lambda index: _sync_once(
                        client, local_url, integration_id, index, key_prefix
                    ),
                    range(1, requests + 1),
                )
            )
        elapsed_seconds = time.perf_counter() - started
        api_process_after = _process_snapshot(api_pid)

    report: dict[str, Any] = {
        "run_date_utc": datetime.now(timezone.utc).isoformat(),
        "api_origin": local_url,
        "integration_id": integration_id,
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            **_memory_snapshot(),
        },
        "configured_worker_counts": {
            "api_processes": api_worker_count,
            "rq_workers": rq_worker_count,
        },
        "api_process_observations": {
            "pid": api_pid,
            "before": api_process_before,
            "after": api_process_after,
            "note": "Linux /proc samples, not peak memory or a service-level objective.",
        },
        "summary": _summarize(
            results,
            elapsed_seconds,
            partner_type=partner_type,
            concurrency=concurrency,
        ),
        "runs": results,
    }
    if include_db_diagnostics:
        report["database_diagnostics"] = _database_diagnostics(integration_id)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Benchmark catalog ingestion against a local Alpha/Beta simulator."
    )
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--integration-id", required=True)
    parser.add_argument("--merchant-id", required=True)
    parser.add_argument("--store-id", required=True)
    parser.add_argument("--partner-type", choices=("alpha", "beta"), default="alpha")
    parser.add_argument("--requests", type=int, default=10)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument(
        "--api-worker-count",
        type=int,
        help="API process/worker count for environment metadata; not auto-detected.",
    )
    parser.add_argument(
        "--rq-worker-count",
        type=int,
        help="RQ worker process count for environment metadata; not auto-detected.",
    )
    parser.add_argument(
        "--api-pid",
        type=int,
        help="Optional local API PID for before/after RSS and CPU-time samples.",
    )
    parser.add_argument("--output", default="artifacts/catalog-benchmark.json")
    parser.add_argument("--include-db-diagnostics", action="store_true")
    args = parser.parse_args(argv)
    token = os.getenv("INTEGRATIONHUB_ACCESS_TOKEN", "")
    try:
        report = run_benchmark(
            api_url=args.api_url,
            access_token=token,
            integration_id=args.integration_id,
            merchant_id=args.merchant_id,
            store_id=args.store_id,
            partner_type=args.partner_type,
            requests=args.requests,
            concurrency=args.concurrency,
            output=Path(args.output),
            api_worker_count=args.api_worker_count,
            rq_worker_count=args.rq_worker_count,
            api_pid=args.api_pid,
            include_db_diagnostics=args.include_db_diagnostics,
        )
    except Exception as exc:
        print(f"Catalog benchmark failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report["summary"], indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
    *,
    api_url: str,
    access_token: str,
    integration_id: str,
    merchant_id: str,
    store_id: str,
    partner_type: str,
    requests: int,
    concurrency: int,
    output: Path,
    api_worker_count: int | None = None,
    rq_worker_count: int | None = None,
    include_db_diagnostics: bool = False,
) -> dict[str, Any]:
    """Configure a local simulator connection and issue bounded sync requests."""
    local_url = _validate_local_api_url(api_url)
    for value, label in (
        (integration_id, "integration_id"),
        (merchant_id, "merchant_id"),
        (store_id, "store_id"),
    ):
        try:
            uuid.UUID(value)
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError(f"{label} must be a UUID") from exc
    if partner_type not in {"alpha", "beta"}:
        raise ValueError("partner_type must be alpha or beta")
    if isinstance(requests, bool) or not 1 <= requests <= 1000:
        raise ValueError("requests must be between 1 and 1000")
    if isinstance(concurrency, bool) or not 1 <= concurrency <= 32:
        raise ValueError("concurrency must be between 1 and 32")
    if not access_token.strip():
        raise ValueError("An access token is required through the environment.")
    for worker_count, label in (
        (api_worker_count, "api_worker_count"),
        (rq_worker_count, "rq_worker_count"),
    ):
        if worker_count is not None and (
            isinstance(worker_count, bool) or worker_count < 1
        ):
            raise ValueError(f"{label} must be a positive integer when supplied.")

    headers = {"Authorization": f"Bearer {access_token}"}
    timeout = httpx.Timeout(90.0, connect=5.0)
    key_prefix = f"local-benchmark-{uuid.uuid4().hex[:12]}"
    with httpx.Client(
        headers=headers,
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
    ) as client:
        _configure_connection(
            client, local_url, integration_id, merchant_id, store_id, partner_type
        )
        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            results = list(
                executor.map(
                    lambda index: _sync_once(
                        client, local_url, integration_id, index, key_prefix
                    ),
                    range(1, requests + 1),
                )
            )
        elapsed_seconds = time.perf_counter() - started

    report: dict[str, Any] = {
        "run_date_utc": datetime.now(timezone.utc).isoformat(),
        "api_origin": local_url,
        "integration_id": integration_id,
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            **_memory_snapshot(),
        },
        "configured_worker_counts": {
            "api_processes": api_worker_count,
            "rq_workers": rq_worker_count,
        },
        "summary": _summarize(
            results,
            elapsed_seconds,
            partner_type=partner_type,
            concurrency=concurrency,
        ),
        "runs": results,
    }
    if include_db_diagnostics:
        report["database_diagnostics"] = _database_diagnostics(integration_id)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Benchmark catalog ingestion against a local Alpha/Beta simulator."
    )
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--integration-id", required=True)
    parser.add_argument("--merchant-id", required=True)
    parser.add_argument("--store-id", required=True)
    parser.add_argument("--partner-type", choices=("alpha", "beta"), default="alpha")
    parser.add_argument("--requests", type=int, default=10)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument(
        "--api-worker-count",
        type=int,
        help="API process/worker count for environment metadata; not auto-detected.",
    )
    parser.add_argument(
        "--rq-worker-count",
        type=int,
        help="RQ worker process count for environment metadata; not auto-detected.",
    )
    parser.add_argument("--output", default="artifacts/catalog-benchmark.json")
    parser.add_argument("--include-db-diagnostics", action="store_true")
    args = parser.parse_args(argv)
    token = os.getenv("INTEGRATIONHUB_ACCESS_TOKEN", "")
    try:
        report = run_benchmark(
            api_url=args.api_url,
            access_token=token,
            integration_id=args.integration_id,
            merchant_id=args.merchant_id,
            store_id=args.store_id,
            partner_type=args.partner_type,
            requests=args.requests,
            concurrency=args.concurrency,
            output=Path(args.output),
            api_worker_count=args.api_worker_count,
            rq_worker_count=args.rq_worker_count,
            include_db_diagnostics=args.include_db_diagnostics,
        )
    except Exception as exc:
        print(f"Catalog benchmark failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report["summary"], indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
