"""Unit tests for the catalog recovery loop hosted by the RQ worker."""

from __future__ import annotations

from app.workers import catalog_recovery_scheduler


class StopAfterWait:
    def __init__(self, *, stop_after: int = 1) -> None:
        self.stop_after = stop_after
        self.waits: list[float] = []

    def is_set(self) -> bool:
        return False

    def wait(self, timeout: float) -> bool:
        self.waits.append(timeout)
        return len(self.waits) >= self.stop_after


def test_recovery_scheduler_runs_immediately_then_waits_for_configured_interval(
    monkeypatch,
    caplog,
) -> None:
    monkeypatch.setattr(
        catalog_recovery_scheduler.settings,
        "CATALOG_SYNC_RECOVERY_INTERVAL_SECONDS",
        17,
    )
    monkeypatch.setattr(
        catalog_recovery_scheduler.settings,
        "CATALOG_SYNC_RECOVERY_BATCH_SIZE",
        23,
    )
    calls: list[dict[str, object]] = []

    def recover(**kwargs):
        calls.append(kwargs)
        return []

    caplog.set_level("INFO", logger=catalog_recovery_scheduler.logger.name)
    stop_event = StopAfterWait()
    catalog_recovery_scheduler.run_catalog_recovery_scheduler(
        stop_event,
        recovery_callable=recover,
    )

    assert calls == [{"limit": 23, "dry_run": False}]
    assert stop_event.waits == [17]
    assert "Catalog abandoned-run recovery sweep completed" in caplog.text
    completion = next(
        record
        for record in caplog.records
        if record.getMessage() == "Catalog abandoned-run recovery sweep completed"
    )
    assert completion.extra_fields["recovered_count"] == 0
    assert completion.extra_fields["batch_size"] == 23


def test_recovery_scheduler_survives_a_transient_failure_and_retries_next_interval(
    monkeypatch,
    caplog,
) -> None:
    monkeypatch.setattr(
        catalog_recovery_scheduler.settings,
        "CATALOG_SYNC_RECOVERY_INTERVAL_SECONDS",
        11,
    )
    monkeypatch.setattr(
        catalog_recovery_scheduler.settings,
        "CATALOG_SYNC_RECOVERY_BATCH_SIZE",
        7,
    )
    attempts = 0

    def recover(**kwargs):
        nonlocal attempts
        attempts += 1
        assert kwargs == {"limit": 7, "dry_run": False}
        if attempts == 1:
            raise RuntimeError("transient database outage")
        return [{"run_id": "recovered-run", "integration_id": "integration"}]

    stop_event = StopAfterWait(stop_after=2)
    catalog_recovery_scheduler.run_catalog_recovery_scheduler(
        stop_event,
        recovery_callable=recover,
    )

    assert attempts == 2
    assert stop_event.waits == [11, 11]
    assert "Abandoned catalog-run recovery sweep failed." in caplog.text
    assert "Recovered abandoned catalog ingestion runs" in caplog.text
