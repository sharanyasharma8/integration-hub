"""Periodic abandoned catalog-run recovery in the existing worker process."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from app.core.config import settings
from app.services.catalog_ingestion_recovery import (
    recover_abandoned_catalog_runs_with_session,
)

logger = logging.getLogger("integrationhub.worker.catalog_recovery")

RecoveryCallable = Callable[..., list[dict[str, Any]]]


def run_catalog_recovery_scheduler(
    stop_event: threading.Event,
    *,
    recovery_callable: RecoveryCallable | None = None,
) -> None:
    """Run bounded lease recovery immediately and then at a fixed cadence.

    Every worker replica may run this loop. PostgreSQL FOR UPDATE SKIP LOCKED
    in the recovery service makes competing iterations claim disjoint runs.
    The loop is deliberately isolated from the RQ job queue: catalog sync is
    synchronous and recovery must continue even while the webhook queue is
    idle or backlogged.
    """
    recover = recovery_callable or recover_abandoned_catalog_runs_with_session
    interval_seconds = int(settings.CATALOG_SYNC_RECOVERY_INTERVAL_SECONDS)
    batch_size = int(settings.CATALOG_SYNC_RECOVERY_BATCH_SIZE)

    while not stop_event.is_set():
        try:
            recovered = recover(limit=batch_size, dry_run=False)
            logger.info(
                "Catalog abandoned-run recovery sweep completed",
                extra={
                    "extra_fields": {
                        "recovered_count": len(recovered),
                        "batch_size": batch_size,
                    }
                },
            )
            if recovered:
                logger.warning(
                    "Recovered abandoned catalog ingestion runs",
                    extra={
                        "extra_fields": {
                            "recovered_count": len(recovered),
                            "run_ids": [item["run_id"] for item in recovered],
                            "recovery_classification": "abandoned_run_recovered",
                        }
                    },
                )
        except Exception:
            # A transient database failure must not kill the long-lived worker.
            # The next interval retries the bounded sweep.
            logger.exception("Abandoned catalog-run recovery sweep failed.")

        if stop_event.wait(interval_seconds):
            break
