#!/usr/bin/env python3
"""Exercise catalog recovery after killing a separate process holding a run lock.

This drill uses only the ephemeral PostgreSQL database configured for CI. It
creates a synthetic in-progress run, kills a child process while that process
holds the run row lock, expires the lease, and invokes the production recovery
CLI from a fresh process. It never contacts a partner or production service.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import selectors
import subprocess
import sys
import time
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select, text, update

ROOT = Path(__file__).resolve().parents[1]

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _hold_run_lock(run_id: str) -> None:
    """Hold a durable processing run lock until the parent kills this process."""
    from app.core.database import SessionLocal
    from app.models.catalog_ingestion import CatalogIngestionRun

    db = SessionLocal()
    try:
        statement = (
            select(CatalogIngestionRun)
            .where(CatalogIngestionRun.id == uuid.UUID(run_id))
            .with_for_update()
        )
        run = db.execute(statement).scalar_one()
        print(f"LOCKED:{run.id}", flush=True)
        while True:
            time.sleep(30)
    finally:
        db.rollback()
        db.close()


def _create_abandoned_run() -> dict[str, uuid.UUID]:
    """Create a committed processing run and partial audit rows for the drill."""
    from app.core.database import SessionLocal
    from app.models.catalog_ingestion import (
        CatalogIngestionRecord,
        CatalogIngestionRun,
    )
    from app.models.integration import Integration
    from app.models.user import User
    from app.models.webhook import Webhook

    owner_id: uuid.UUID | None = None
    db = SessionLocal()
    try:
        owner = User(
            email=f"recovery-process-{uuid.uuid4().hex}@example.test",
            hashed_password="process-recovery-drill-only",
            full_name="Catalog recovery process drill",
        )
        db.add(owner)
        db.flush()
        owner_id = owner.id

        integration = Integration(
            owner_id=owner.id,
            name="Isolated catalog recovery process drill",
        )
        db.add(integration)
        db.flush()

        webhook = Webhook(
            integration_id=integration.id,
            target_url="https://catalog-recovery-subscriber.example.test/events",
            event_type="catalog.sync.completed",
            signing_secret="drill-only-encrypted-placeholder",
            is_active=True,
        )
        db.add(webhook)

        now = db.execute(select(func.now())).scalar_one()
        run = CatalogIngestionRun(
            integration_id=integration.id,
            request_idempotency_key=f"process-kill-{uuid.uuid4()}",
            partner_schema_version="alpha-v1",
            raw_catalog_snapshot={},
            payload_hash=hashlib.sha256(b"").hexdigest(),
            status="processing",
            started_at=now - timedelta(minutes=10),
            lease_token=uuid.uuid4(),
            lease_expires_at=now + timedelta(minutes=5),
            received_record_count=3,
            error_info={
                "partner_type": "alpha",
                "retry_count": 0,
                "request_identity": "isolated-process-kill-drill",
            },
        )
        db.add(run)
        db.flush()

        db.add_all(
            [
                CatalogIngestionRecord(
                    run_id=run.id,
                    record_index=0,
                    external_product_id="drill-product-1",
                    raw_record={"product_id": "drill-product-1"},
                    outcome_status="created",
                    validation_errors=[],
                    processing_started_at=now - timedelta(minutes=9),
                    processing_completed_at=now - timedelta(minutes=8),
                ),
                CatalogIngestionRecord(
                    run_id=run.id,
                    record_index=1,
                    external_product_id="drill-product-2",
                    raw_record={"product_id": "drill-product-2"},
                    outcome_status="created",
                    validation_errors=[],
                    processing_started_at=now - timedelta(minutes=7),
                    processing_completed_at=None,
                ),
            ]
        )
        db.commit()
        return {
            "owner_id": owner_id,
            "integration_id": integration.id,
            "webhook_id": webhook.id,
            "run_id": run.id,
        }
    except Exception:
        db.rollback()
        if owner_id is not None:
            db.execute(delete(User).where(User.id == owner_id))
            db.commit()
        raise
    finally:
        db.close()


def _spawn_and_kill_lock_holder(run_id: uuid.UUID) -> float:
    """Start a child process, observe its row lock, then terminate it abruptly."""
    env = os.environ.copy()
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{ROOT}{os.pathsep}{existing_pythonpath}"
        if existing_pythonpath
        else str(ROOT)
    )
    env["PYTHONUNBUFFERED"] = "1"
    process = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "--hold-lock", str(run_id)],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    started = time.perf_counter()
    try:
        if process.stdout is None:
            raise RuntimeError("Child process stdout pipe was not created.")
        selector = selectors.DefaultSelector()
        try:
            selector.register(process.stdout, selectors.EVENT_READ)
            ready = selector.select(timeout=20)
        finally:
            selector.close()
        if not ready:
            raise TimeoutError("Lock-holding child process did not become ready.")
        line = process.stdout.readline().strip()
        if not line.startswith(f"LOCKED:{run_id}"):
            raise RuntimeError(
                "Child process did not confirm the expected database row lock: "
                f"{line[:300]!r}"
            )
        process.kill()
        return_code = process.wait(timeout=10)
        elapsed = time.perf_counter() - started
        if return_code == 0:
            raise RuntimeError("Lock-holding child exited normally; kill was not observed.")
        return elapsed
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


def _expire_lease(run_id: uuid.UUID) -> None:
    """Make the lease eligible only after the lock-holding worker was killed."""
    from app.core.database import SessionLocal
    from app.models.catalog_ingestion import CatalogIngestionRun

    db = SessionLocal()
    try:
        db.execute(
            update(CatalogIngestionRun)
            .where(CatalogIngestionRun.id == run_id)
            .values(lease_expires_at=func.now() - text("INTERVAL '1 second'"))
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _run_recovery_cli(*, dry_run: bool) -> tuple[dict[str, Any], float]:
    command = [
        sys.executable,
        "scripts/recover_abandoned_catalog_runs.py",
        "--limit",
        "10",
    ]
    if dry_run:
        command.append("--dry-run")
    started = time.perf_counter()
    env = os.environ.copy()
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{ROOT}{os.pathsep}{existing_pythonpath}"
        if existing_pythonpath
        else str(ROOT)
    )
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=45,
    )
    elapsed = time.perf_counter() - started
    if completed.returncode != 0:
        raise RuntimeError(
            "Recovery CLI failed with exit code "
            f"{completed.returncode}: {completed.stderr[-2000:]}"
        )
    try:
        return json.loads(completed.stdout), elapsed
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Recovery CLI did not return valid JSON: {completed.stdout[-1000:]}"
        ) from exc


def _verify_recovered_state(
    ids: dict[str, uuid.UUID],
) -> dict[str, Any]:
    """Verify terminal state, lease fencing, audit rows and no completion outbox."""
    from app.core.database import SessionLocal
    from app.models.catalog_ingestion import (
        CatalogIngestionRecord,
        CatalogIngestionRun,
    )
    from app.models.webhook_delivery import WebhookDelivery

    db = SessionLocal()
    try:
        run = db.execute(
            select(CatalogIngestionRun)
            .where(CatalogIngestionRun.id == ids["run_id"])
        ).scalar_one()
        records = db.execute(
            select(CatalogIngestionRecord)
            .where(CatalogIngestionRecord.run_id == ids["run_id"])
            .order_by(CatalogIngestionRecord.record_index)
        ).scalars().all()
        deliveries = db.scalar(
            select(func.count())
            .select_from(WebhookDelivery)
            .where(
                WebhookDelivery.webhook_id == ids["webhook_id"],
                WebhookDelivery.event_type == "catalog.sync.completed",
            )
        )

        expected = {
            "status": "failed",
            "completed": True,
            "lease_cleared": True,
            "received_record_count": 3,
            "successful_record_count": 1,
            "failed_record_count": 2,
            "audit_rows": 3,
            "record_outcomes": ["created", "failed", "failed"],
            "completion_deliveries": 0,
            "partner_retry_issued": False,
        }
        actual = {
            "status": run.status,
            "completed": run.completed_at is not None,
            "lease_cleared": (
                run.lease_token is None and run.lease_expires_at is None
            ),
            "received_record_count": run.received_record_count,
            "successful_record_count": run.successful_record_count,
            "failed_record_count": run.failed_record_count,
            "audit_rows": len(records),
            "record_outcomes": [record.outcome_status for record in records],
            "completion_deliveries": int(deliveries or 0),
            "partner_retry_issued": bool(
                (run.error_info or {}).get("recovery", {}).get(
                    "partner_retry_issued", False
                )
            ),
        }
        if actual != expected:
            raise AssertionError(
                f"Recovered database state did not meet expectations: "
                f"expected={expected!r}, actual={actual!r}"
            )
        return actual
    finally:
        db.close()


def _delete_drill_owner(owner_id: uuid.UUID) -> None:
    from app.core.database import SessionLocal
    from app.models.user import User
    from sqlalchemy import delete

    db = SessionLocal()
    try:
        db.execute(delete(User).where(User.id == owner_id))
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def run_drill(output_path: Path) -> dict[str, Any]:
    """Run the complete isolated process-kill and recovery scenario."""
    from app.core.database import SessionLocal
    from app.models.catalog_ingestion import CatalogIngestionRun

    ids = _create_abandoned_run()
    try:
        kill_seconds = _spawn_and_kill_lock_holder(ids["run_id"])
        _expire_lease(ids["run_id"])

        preview, dry_run_seconds = _run_recovery_cli(dry_run=True)
        if preview.get("eligible_or_recovered_count") != 1:
            raise AssertionError(f"Dry-run preview was unexpected: {preview!r}")
        if preview.get("partner_retry_issued") is not False:
            raise AssertionError("Dry-run preview must not issue a partner retry.")

        db = SessionLocal()
        try:
            still_processing = db.get(CatalogIngestionRun, ids["run_id"])
            if (
                still_processing is None
                or still_processing.status != "processing"
                or still_processing.lease_token is None
            ):
                raise AssertionError("Recovery dry-run changed the durable run state.")
        finally:
            db.close()

        result, recovery_seconds = _run_recovery_cli(dry_run=False)
        if result.get("eligible_or_recovered_count") != 1:
            raise AssertionError(f"Recovery CLI result was unexpected: {result!r}")
        if (
            result.get("partner_retry_issued") is not False
            or result.get("completion_outbox_emitted") is not False
        ):
            raise AssertionError("Recovery CLI must not retry or emit completion.")

        verified = _verify_recovered_state(ids)
        report: dict[str, Any] = {
            "evidence_type": "isolated_ci_process_kill_recovery_drill",
            "production_traffic": False,
            "partner_requests": 0,
            "child_process_killed": True,
            "dry_run_preview_count": preview["eligible_or_recovered_count"],
            "recovered_count": result["eligible_or_recovered_count"],
            "process_kill_and_lock_release_seconds": round(kill_seconds, 4),
            "dry_run_cli_seconds": round(dry_run_seconds, 4),
            "recovery_cli_seconds": round(recovery_seconds, 4),
            "verified_database_state": verified,
            "limitations": [
                "The drill uses synthetic rows in the ephemeral CI PostgreSQL database.",
                "A child process holds the durable run row lock and is killed; the "
                "recovery CLI then runs in a separate process.",
                "It does not terminate a live partner HTTP request or a production worker.",
                "No partner retry or completion webhook is generated.",
            ],
        }
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return report
    finally:
        _delete_drill_owner(ids["owner_id"])


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--hold-lock":
        _hold_run_lock(sys.argv[2])
        return 0

    parser = argparse.ArgumentParser(
        description="Run an isolated catalog process-kill and recovery drill."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("artifacts/catalog-recovery-drill/process_recovery.json"),
        help="Path for the machine-readable drill evidence.",
    )
    args = parser.parse_args()
    try:
        report = run_drill(args.output)
    except Exception as exc:
        print(f"Catalog recovery process drill failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
