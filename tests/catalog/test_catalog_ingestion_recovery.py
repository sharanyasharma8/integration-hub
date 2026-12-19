"""PostgreSQL integration coverage for abandoned catalog ingestion recovery."""

from __future__ import annotations

import hashlib
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import delete, event, func, select
from sqlalchemy.orm import Session
from types import SimpleNamespace

from app.core.database import SessionLocal
from app.models.catalog_ingestion import CatalogIngestionRecord, CatalogIngestionRun
from app.models.integration import Integration
from app.models.user import User
from app.routes.v1.metrics import metrics as render_metrics
from app.models.webhook import Webhook
from app.models.webhook_delivery import WebhookDelivery
from app.repositories.catalog_repository import CatalogRepository
from app.services.catalog_ingestion_lease import (
    CatalogRunLeaseHeartbeat,
    CatalogRunLeaseLostError,
)
from app.services.catalog_ingestion_recovery import (\n    recover_abandoned_catalog_runs,\n    recover_abandoned_catalog_runs_with_session,\n)
from app.services.catalog_ingestion_service import CatalogIngestionService

EMPTY_HASH = hashlib.sha256(b"").hexdigest()


def create_owner_context(db: Session) -> tuple[User, Integration]:
    owner = User(
        email=f"{uuid.uuid4()}@example.test",
        hashed_password="catalog-recovery-test-hash",
        full_name="Catalog recovery test",
    )
    db.add(owner)
    db.flush()
    integration = Integration(owner_id=owner.id, name="Catalog recovery test")
    db.add(integration)
    db.flush()
    return owner, integration


def create_run(
    db: Session,
    integration_id: uuid.UUID,
    *,
    key: str | None = None,
    lease_offset_seconds: int = -300,
    received_record_count: int = 0,
    records: bool = False,
) -> tuple[CatalogIngestionRun, uuid.UUID]:
    now = db.execute(select(func.now())).scalar_one()
    token = uuid.uuid4()
    run = CatalogIngestionRun(
        integration_id=integration_id,
        request_idempotency_key=key or f"abandoned-{uuid.uuid4()}",
        partner_schema_version="alpha-v1",
        raw_catalog_snapshot={},
        payload_hash=EMPTY_HASH,
        status="processing",
        started_at=now - timedelta(minutes=10),
        lease_token=token,
        lease_expires_at=now + timedelta(seconds=lease_offset_seconds),
        received_record_count=received_record_count,
        error_info={
            "request_identity": "recovery-test-identity",
            "partner_type": "alpha",
            "retry_count": 2,
        },
    )
    db.add(run)
    db.flush()

    if records:
        db.add_all(
            [
                CatalogIngestionRecord(
                    run_id=run.id,
                    record_index=0,
                    external_product_id="product-1",
                    raw_record={"product_id": "product-1"},
                    outcome_status="created",
                    validation_errors=[],
                    processing_started_at=now - timedelta(minutes=9),
                    processing_completed_at=now - timedelta(minutes=8),
                ),
                CatalogIngestionRecord(
                    run_id=run.id,
                    record_index=1,
                    external_product_id="product-2",
                    raw_record={"product_id": "product-2"},
                    outcome_status="updated",
                    validation_errors=[],
                    processing_started_at=now - timedelta(minutes=7),
                    processing_completed_at=None,
                ),
            ]
        )
        db.flush()
    return run, token


def delete_owner(owner_id: uuid.UUID | None) -> None:
    if owner_id is None:
        return
    db = SessionLocal()
    try:
        db.execute(delete(User).where(User.id == owner_id))
        db.commit()
    finally:
        db.close()


def test_unexpired_run_is_not_recovered_and_dry_run_is_read_only() -> None:
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration = create_owner_context(db)
        owner_id = owner.id
        run, token = create_run(
            db,
            integration.id,
            lease_offset_seconds=3600,
            received_record_count=0,
        )
        db.commit()
        run_id = run.id

        preview = recover_abandoned_catalog_runs(db, limit=10, dry_run=True)
        assert preview == []
        assert db.get(CatalogIngestionRun, run_id).status == "processing"

        recovered = recover_abandoned_catalog_runs(db, limit=10)
        assert recovered == []
        current = db.get(CatalogIngestionRun, run_id)
        assert current is not None
        assert current.status == "processing"
        assert current.lease_token == token
        assert current.lease_expires_at is not None
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_expired_run_reconciles_partial_audit_without_success_outbox_or_retry(monkeypatch) -> None:
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration = create_owner_context(db)
        owner_id = owner.id
        webhook = Webhook(
            integration_id=integration.id,
            target_url="https://catalog-subscriber.example.test/events",
            event_type="catalog.sync.completed",
            signing_secret="test-encrypted-placeholder",
            is_active=True,
        )
        db.add(webhook)
        db.flush()
        run, token = create_run(
            db,
            integration.id,
            key="abandoned-partial-run",
            lease_offset_seconds=-60,
            received_record_count=3,
            records=True,
        )
        run_id = run.id
        stale_run = run
        db.commit()

        recovered = recover_abandoned_catalog_runs(db, limit=10)
        assert len(recovered) == 1
        assert recovered[0]["run_id"] == str(run_id)
        assert recovered[0]["classification"] == "abandoned_run_recovered"

        current = db.execute(
            select(CatalogIngestionRun)
            .where(CatalogIngestionRun.id == run_id)
            .execution_options(populate_existing=True)
        ).scalar_one()
        assert current.status == "failed"
        assert current.completed_at is not None
        assert current.lease_token is None
        assert current.lease_expires_at is None
        assert current.received_record_count == 3
        assert current.successful_record_count == 1
        assert current.rejected_record_count == 0
        assert current.skipped_record_count == 0
        assert current.failed_record_count == 2
        assert current.error_info["retry_count"] == 2
        assert current.error_info["error"]["code"] == "abandoned_run_recovered"
        assert current.error_info["recovery"]["partner_retry_issued"] is False

        monkeypatch.setattr(
            "app.routes.v1.metrics.get_delivery_queue",
            lambda: SimpleNamespace(count=0),
        )
        metrics_response = render_metrics(db=db)
        assert metrics_response.status_code == 200
        assert (
            b"integrationhub_catalog_abandoned_runs_recovered_total 1"
            in metrics_response.body
        )

        audit = db.execute(
            select(CatalogIngestionRecord)
            .where(CatalogIngestionRecord.run_id == run_id)
            .order_by(CatalogIngestionRecord.record_index)
        ).scalars().all()
        assert len(audit) == 3
        assert [record.record_index for record in audit] == [0, 1, 2]
        assert audit[0].outcome_status == "created"
        assert audit[1].outcome_status == "failed"
        assert audit[1].processing_completed_at is not None
        assert audit[2].outcome_status == "failed"
        assert audit[2].external_product_id is None
        assert audit[2].raw_record["recovery"]["classification"] == (
            "abandoned_run_record_unavailable"
        )

        deliveries = db.scalar(
            select(func.count())
            .select_from(WebhookDelivery)
            .where(
                WebhookDelivery.webhook_id == webhook.id,
                WebhookDelivery.event_type == "catalog.sync.completed",
                WebhookDelivery.idempotency_key == f"catalog-run:{run_id}",
            )
        )
        assert int(deliveries or 0) == 0

        # Reusing the original key returns its recovered terminal run; it does
        # not reserve another run or send the partner request again.
        existing, created = CatalogRepository(db).reserve_run(
            integration_id=integration.id,
            idempotency_key="abandoned-partial-run",
            partner_schema_version="alpha-v1",
            request_identity="recovery-test-identity",
            partner_type="alpha",
        )
        assert created is False
        assert existing.id == run_id
        assert existing.status == "failed"

        # A late original request carrying the pre-recovery token cannot
        # overwrite the recovery classification or fabricate another outcome.
        late_service = CatalogIngestionService(db)
        late_result = late_service._finalize_failed_run(
            run=stale_run,
            connection=None,
            retry_count=99,
            lease_token=token,
            error_code="late_original_failure",
            message="stale request must not overwrite recovery",
        )
        assert late_result.status == "failed"
        assert late_result.error_info["error"]["code"] == "abandoned_run_recovered"
        assert late_result.error_info["retry_count"] == 2

        # The original process cannot enter the product/outbox transaction
        # with its pre-recovery fencing token.
        with pytest.raises(CatalogRunLeaseLostError):
            late_service._ingest_snapshot(
                run=stale_run,
                connection=None,
                snapshot=SimpleNamespace(
                    schema_version="alpha-v1",
                    records=[],
                    catalog_updated_at=None,
                ),
                raw_payload={"catalog": []},
                retry_count=99,
                replay_of_run_id=None,
                lease_token=token,
            )
        assert db.scalar(
            select(func.count())
            .select_from(CatalogIngestionRecord)
            .where(CatalogIngestionRecord.run_id == run_id)
        ) == 3

        # Recovery is idempotent: the row is terminal and no longer eligible.
        assert recover_abandoned_catalog_runs(db, limit=10) == []
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_concurrent_recovery_attempt_skips_a_locked_run_then_recovers_it() -> None:
    owner_id = None
    setup = SessionLocal()
    lock_holder = None
    try:
        owner, integration = create_owner_context(setup)
        owner_id = owner.id
        run, _token = create_run(
            setup,
            integration.id,
            lease_offset_seconds=-60,
            received_record_count=0,
        )
        run_id = run.id
        setup.commit()

        lock_holder = SessionLocal()
        lock_holder.execute(
            select(CatalogIngestionRun)
            .where(CatalogIngestionRun.id == run_id)
            .with_for_update()
        ).scalar_one()

        def competing_recovery() -> list[dict]:
            with SessionLocal() as worker_db:
                return recover_abandoned_catalog_runs(worker_db, limit=1)

        with ThreadPoolExecutor(max_workers=1) as pool:
            competing = pool.submit(competing_recovery)
            assert competing.result(timeout=10) == []

        lock_holder.rollback()
        lock_holder.close()
        lock_holder = None

        with SessionLocal() as recovery_db:
            recovered = recover_abandoned_catalog_runs(recovery_db, limit=1)
            assert len(recovered) == 1
            assert recovered[0]["run_id"] == str(run_id)
    finally:
        if lock_holder is not None:
            lock_holder.rollback()
            lock_holder.close()
        setup.rollback()
        setup.close()
        delete_owner(owner_id)


def test_two_parallel_recovery_workers_claim_distinct_expired_runs() -> None:
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration = create_owner_context(db)
        owner_id = owner.id
        first, _ = create_run(db, integration.id, lease_offset_seconds=-60)
        second, _ = create_run(db, integration.id, lease_offset_seconds=-60)
        expected = {str(first.id), str(second.id)}
        db.commit()

        barrier = threading.Barrier(2)

        def worker() -> list[dict]:
            with SessionLocal() as worker_db:
                barrier.wait(timeout=5)
                return recover_abandoned_catalog_runs(worker_db, limit=1)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(worker) for _ in range(2)]
            recovered = [item for future in futures for item in future.result(timeout=15)]

        assert len(recovered) == 2
        assert {item["run_id"] for item in recovered} == expected
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_heartbeat_renews_live_run_and_recovery_leaves_it_alone() -> None:
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration = create_owner_context(db)
        owner_id = owner.id
        run, token = create_run(
            db,
            integration.id,
            lease_offset_seconds=60,
            received_record_count=0,
        )
        run_id = run.id
        original_expiry = run.lease_expires_at
        db.commit()

        with CatalogRunLeaseHeartbeat(
            run_id=run_id,
            lease_token=token,
            lease_ttl_seconds=300,
            heartbeat_interval_seconds=0.02,
        ) as heartbeat:
            time.sleep(0.10)
            assert heartbeat.lost is False
            current = db.execute(
                select(CatalogIngestionRun)
                .where(CatalogIngestionRun.id == run_id)
                .execution_options(populate_existing=True)
            ).scalar_one()
            assert current.lease_expires_at > original_expiry
            assert recover_abandoned_catalog_runs(db, limit=10) == []
            assert current.status == "processing"
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_recovery_transaction_failure_rolls_back_run_and_audit_mutations() -> None:
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration = create_owner_context(db)
        owner_id = owner.id
        run, token = create_run(
            db,
            integration.id,
            lease_offset_seconds=-60,
            received_record_count=1,
            records=False,
        )
        run_id = run.id
        db.commit()

        def fail_commit(_session: Session) -> None:
            raise RuntimeError("injected recovery commit failure")

        event.listen(db, "before_commit", fail_commit)
        try:
            with pytest.raises(RuntimeError, match="injected recovery commit failure"):
                recover_abandoned_catalog_runs(db, limit=10)
        finally:
            event.remove(db, "before_commit", fail_commit)
        db.close()

        with SessionLocal() as verify:
            current = verify.get(CatalogIngestionRun, run_id)
            assert current is not None
            assert current.status == "processing"
            assert current.lease_token == token
            assert current.lease_expires_at is not None
            assert current.failed_record_count == 0
            records = verify.scalars(
                select(CatalogIngestionRecord).where(
                    CatalogIngestionRecord.run_id == run_id
                )
            ).all()
            assert records == []
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_recovery_rejects_invalid_batch_limits() -> None:
    db = SessionLocal()
    try:
        for invalid in (0, -1, 1001, True, 1.5):
            with pytest.raises(ValueError):
                recover_abandoned_catalog_runs(db, limit=invalid)
    finally:
        db.close()

def test_heartbeat_loses_fence_after_recovery_terminalizes_the_run() -> None:
    owner_id = None
    setup = SessionLocal()
    try:
        owner, integration = create_owner_context(setup)
        owner_id = owner.id
        run, token = create_run(
            setup,
            integration.id,
            lease_offset_seconds=-60,
            received_record_count=0,
        )
        run_id = run.id
        setup.commit()

        with SessionLocal() as recovery_db:
            recovered = recover_abandoned_catalog_runs(recovery_db, limit=1)
            assert len(recovered) == 1

        with CatalogRunLeaseHeartbeat(
            run_id=run_id,
            lease_token=token,
            lease_ttl_seconds=300,
            heartbeat_interval_seconds=0.02,
        ) as stale_heartbeat:
            time.sleep(0.08)
            assert stale_heartbeat.lost is True

        with SessionLocal() as verify:
            current = verify.get(CatalogIngestionRun, run_id)
            assert current is not None
            assert current.status == "failed"
            assert current.lease_token is None
            assert current.error_info["error"]["code"] == "abandoned_run_recovered"
    finally:
        setup.rollback()
        setup.close()
        delete_owner(owner_id)



def test_expired_run_is_recovered_after_original_session_is_closed() -> None:
    """A fresh recovery session can finalize state left durable by a lost worker."""
    owner_id = None
    seed = SessionLocal()
    try:
        owner, integration = create_owner_context(seed)
        owner_id = owner.id
        run, _token = create_run(
            seed,
            integration.id,
            key="restart-boundary-recovery",
            lease_offset_seconds=-60,
            received_record_count=3,
            records=True,
        )
        run_id = run.id
        seed.commit()
    finally:
        seed.close()

    # The recovery helper opens its own database session, as it does in the CLI
    # and worker lifecycle after the original process/session is gone.
    try:
        recovered = recover_abandoned_catalog_runs_with_session(limit=10)
        assert len(recovered) == 1
        assert recovered[0]["run_id"] == str(run_id)
        assert recovered[0]["classification"] == "abandoned_run_recovered"

        verification = SessionLocal()
        try:
            current = verification.get(CatalogIngestionRun, run_id)
            assert current is not None
            assert current.status == "failed"
            assert current.completed_at is not None
            assert current.lease_token is None
            assert current.lease_expires_at is None
            assert current.received_record_count == 3
            assert current.successful_record_count == 1
            assert current.failed_record_count == 2

            audit = (
                verification.execute(
                    select(CatalogIngestionRecord)
                    .where(CatalogIngestionRecord.run_id == run_id)
                    .order_by(CatalogIngestionRecord.record_index)
                )
                .scalars()
                .all()
            )
            assert len(audit) == 3
            assert all(record.processing_completed_at is not None for record in audit)
            assert [record.outcome_status for record in audit] == [
                "created",
                "failed",
                "failed",
            ]
        finally:
            verification.close()

        assert recover_abandoned_catalog_runs_with_session(limit=10) == []
    finally:
        delete_owner(owner_id)
