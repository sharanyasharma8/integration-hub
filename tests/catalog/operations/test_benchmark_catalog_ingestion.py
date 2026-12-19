from __future__ import annotations

import pytest

from scripts.benchmark_catalog_ingestion import (
    _percentile,
    _process_snapshot,
    _summarize,
    _validate_local_api_url,
)


def test_benchmark_url_accepts_loopback_only() -> None:
    assert _validate_local_api_url("http://127.0.0.1:8000/") == "http://127.0.0.1:8000"
    assert _validate_local_api_url("http://localhost:8000") == "http://localhost:8000"


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",
        "http://192.168.1.5:8000",
        "http://localhost.evil.test:8000",
        "http://user:secret@localhost:8000",
        "http://localhost:8000/path",
    ],
)
def test_benchmark_url_rejects_non_loopback_origins(url: str) -> None:
    with pytest.raises(ValueError):
        _validate_local_api_url(url)


def test_percentile_uses_linear_interpolation() -> None:
    assert _percentile([10.0, 20.0, 30.0], 50) == 20.0
    assert _percentile([10.0, 20.0, 30.0, 40.0], 95) == pytest.approx(38.5)


def test_empty_percentile_has_no_value() -> None:
    assert _percentile([], 95) is None


def test_summary_counts_runs_retries_and_quarantine() -> None:
    results = [
        {
            "duration_ms": 20.0,
            "http_status": 200,
            "status": "completed",
            "received_record_count": 10,
            "successful_record_count": 8,
            "rejected_record_count": 2,
            "retry_count": 1,
        },
        {
            "duration_ms": 40.0,
            "http_status": 200,
            "status": "completed_with_errors",
            "received_record_count": 5,
            "successful_record_count": 3,
            "rejected_record_count": 1,
            "retry_count": 2,
        },
    ]
    summary = _summarize(
        results,
        2.0,
        partner_type="alpha",
        concurrency=2,
    )
    assert summary["api_latency_ms"]["p50"] == 30.0
    assert summary["records"]["received"] == 15
    assert summary["records"]["successful"] == 11
    assert summary["records"]["rejected_quarantined"] == 3
    assert summary["records"]["retry_count"] == 3
    assert summary["records"]["quarantine_rate"] == pytest.approx(0.2)
    assert summary["completed_with_errors_runs"] == 1



def test_process_snapshot_is_safe_for_missing_and_current_pids() -> None:
    import os

    missing = _process_snapshot(-1)
    assert set(missing) == {"resident_memory_bytes", "cpu_seconds"}
    current = _process_snapshot(os.getpid())
    assert set(current) == {"resident_memory_bytes", "cpu_seconds"}
    assert current["resident_memory_bytes"] is None or current["resident_memory_bytes"] > 0
    assert current["cpu_seconds"] is None or current["cpu_seconds"] >= 0


def test_ci_benchmark_acceptance_requires_all_normal_fixture_records() -> None:
    from scripts.run_catalog_benchmark_ci import _validate_successful_summary

    healthy = {
        "http_failures": 0,
        "failed_runs": 0,
        "completed_with_errors_runs": 0,
        "records": {
            "received": 30,
            "successful": 30,
            "rejected_quarantined": 0,
            "failed": 0,
        },
    }
    _validate_successful_summary(healthy, requested_runs=10)

    degraded = {
        **healthy,
        "records": {
            **healthy["records"],
            "successful": 29,
            "rejected_quarantined": 1,
        },
    }
    with pytest.raises(RuntimeError, match="acceptance gate"):
        _validate_successful_summary(degraded, requested_runs=10)
