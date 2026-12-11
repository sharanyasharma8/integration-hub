"""Database-backed heartbeat and fencing helpers for catalog ingestion."""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import func, text, update
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.catalog_ingestion import CatalogIngestionRun

logger = logging.getLogger("integrationhub.catalog_ingestion.lease")


class CatalogRunLeaseLostError(RuntimeError):
    """The current request no longer owns the catalog run lease."""


class CatalogRunLeaseHeartbeat:
    """Renew a run lease on an independent database session while work is live.

    The row token is a fencing token. Renewal is conditional on the run still
    being processing, the token still matching, and the old lease not having
    expired. Once renewal affects zero rows, this process must not finalize the
    run or commit catalog side effects.
    """

    def __init__(
        self,
        *,
        run_id: uuid.UUID,
        lease_token: uuid.UUID,
        lease_ttl_seconds: int,
        session_factory: Callable[[], Session] = SessionLocal,
        heartbeat_interval_seconds: float | None = None,
    ) -> None:
        self.run_id = run_id
        self.lease_token = lease_token
        self.lease_ttl_seconds = int(lease_ttl_seconds)
        default_interval = min(30.0, max(1.0, self.lease_ttl_seconds / 3))
        self.heartbeat_interval_seconds = (
            default_interval
            if heartbeat_interval_seconds is None
            else max(0.01, float(heartbeat_interval_seconds))
        )
        self.session_factory = session_factory
        self._stop = threading.Event()
        self._lost = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def lost(self) -> bool:
        return self._lost.is_set()

    def __enter__(self) -> "CatalogRunLeaseHeartbeat":
        if self._thread is not None:
            raise RuntimeError("Catalog run lease heartbeat cannot be started twice.")
        self._thread = threading.Thread(
            target=self._run,
            name=f"catalog-lease-{self.run_id}",
            daemon=True,
        )
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=max(1.0, self.heartbeat_interval_seconds + 1.0))

    def assert_owned(self) -> None:
        if self.lost:
            raise CatalogRunLeaseLostError(
                "Catalog ingestion run lease was lost; this request cannot finalize the run."
            )

    def _run(self) -> None:
        interval = text(f"INTERVAL '{self.lease_ttl_seconds} seconds'")
        while not self._stop.wait(self.heartbeat_interval_seconds):
            db: Session | None = None
            try:
                db = self.session_factory()
                result = db.execute(
                    update(CatalogIngestionRun)
                    .where(
                        CatalogIngestionRun.id == self.run_id,
                        CatalogIngestionRun.status == "processing",
                        CatalogIngestionRun.lease_token == self.lease_token,
                        CatalogIngestionRun.lease_expires_at > func.now(),
                    )
                    .values(lease_expires_at=func.now() + interval)
                    .execution_options(synchronize_session=False)
                )
                if result.rowcount != 1:
                    db.rollback()
                    self._lost.set()
                    logger.warning(
                        "catalog ingestion lease ownership was lost",
                        extra={"extra_fields": {"run_id": str(self.run_id)}},
                    )
                    return
                db.commit()
            except Exception:
                if db is not None:
                    db.rollback()
                # Do not mark the lease lost solely because the database was
                # temporarily unavailable. A later heartbeat may still renew
                # it before expiry. The commit path independently fences.
                logger.exception(
                    "catalog ingestion lease heartbeat failed",
                    extra={"extra_fields": {"run_id": str(self.run_id)}},
                )
            finally:
                if db is not None:
                    db.close()
