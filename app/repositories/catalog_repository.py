"""Database access for catalog connections, products and ingestion audit."""

from __future__ import annotations

import hashlib
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, selectinload

from app.models.catalog import (
    CatalogCategory,
    CatalogProduct,
    ModifierGroup,
)
from app.models.catalog_connection import CatalogConnection
from app.models.catalog_ingestion import CatalogIngestionRecord, CatalogIngestionRun
from app.models.integration import Integration
from app.models.merchant import Merchant
from app.models.store import Store

EMPTY_PAYLOAD_HASH = hashlib.sha256(b"").hexdigest()


class CatalogRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_owned_integration(
        self, integration_id: uuid.UUID, owner_id: uuid.UUID, *, for_update: bool = False
    ) -> Integration | None:
        statement = select(Integration).where(
            Integration.id == integration_id,
            Integration.owner_id == owner_id,
        )
        if for_update:
            statement = statement.with_for_update()
        return self.db.execute(statement).scalar_one_or_none()

    def get_merchant_for_owner(
        self, merchant_id: uuid.UUID, owner_id: uuid.UUID
    ) -> Merchant | None:
        return self.db.execute(
            select(Merchant).where(
                Merchant.id == merchant_id,
                Merchant.owner_id == owner_id,
            )
        ).scalar_one_or_none()

    def get_store_for_merchant(
        self,
        store_id: uuid.UUID,
        merchant_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> Store | None:
        statement = select(Store).where(
            Store.id == store_id,
            Store.merchant_id == merchant_id,
        )
        if for_update:
            statement = statement.with_for_update()
        return self.db.execute(statement).scalar_one_or_none()

    def get_other_connection_for_store(
        self,
        store_id: uuid.UUID,
        integration_id: uuid.UUID,
    ) -> CatalogConnection | None:
        """Return a connection that already claims this store for another integration."""
        return self.db.execute(
            select(CatalogConnection).where(
                CatalogConnection.store_id == store_id,
                CatalogConnection.integration_id != integration_id,
            ).limit(1)
        ).scalar_one_or_none()

    def has_products_for_store(
        self,
        *,
        integration_id: uuid.UUID,
        store_id: uuid.UUID,
    ) -> bool:
        """Return whether existing catalog products still reference this store."""
        return self.db.execute(
            select(CatalogProduct.id)
            .where(
                CatalogProduct.integration_id == integration_id,
                CatalogProduct.store_id == store_id,
            )
            .limit(1)
        ).scalar_one_or_none() is not None

    def get_connection(
        self, integration_id: uuid.UUID, *, for_update: bool = False
    ) -> CatalogConnection | None:
        statement = select(CatalogConnection).where(
            CatalogConnection.integration_id == integration_id
        )
        if for_update:
            statement = statement.with_for_update()
        return self.db.execute(statement).scalar_one_or_none()

    def save_connection(
        self,
        *,
        integration_id: uuid.UUID,
        merchant_id: uuid.UUID,
        store_id: uuid.UUID,
        partner_type: str,
        partner_schema_version: str,
        is_enabled: bool,
    ) -> CatalogConnection:
        connection = self.get_connection(integration_id, for_update=True)
        if connection is None:
            connection = CatalogConnection(
                integration_id=integration_id,
                merchant_id=merchant_id,
                store_id=store_id,
                partner_type=partner_type,
                partner_schema_version=partner_schema_version,
                is_enabled=is_enabled,
            )
            self.db.add(connection)
        else:
            connection.merchant_id = merchant_id
            connection.store_id = store_id
            connection.partner_type = partner_type
            connection.partner_schema_version = partner_schema_version
            connection.is_enabled = is_enabled
        self.db.flush()
        return connection

    def reserve_run(
        self,
        *,
        integration_id: uuid.UUID,
        idempotency_key: str,
        partner_schema_version: str,
        request_identity: str,
        partner_type: str,
        lease_ttl_seconds: int = 300,
        replay_of_run_id: uuid.UUID | None = None,
    ) -> tuple[CatalogIngestionRun, bool]:
        """Reserve a unique idempotency key before partner I/O begins."""
        run_id = self.db.execute(
            pg_insert(CatalogIngestionRun)
            .values(
                id=uuid.uuid4(),
                integration_id=integration_id,
                request_idempotency_key=idempotency_key,
                partner_schema_version=partner_schema_version,
                raw_catalog_snapshot={},
                payload_hash=EMPTY_PAYLOAD_HASH,
                status="processing",
                lease_token=uuid.uuid4(),
                lease_expires_at=func.now() + timedelta(seconds=lease_ttl_seconds),
                error_info={
                    "request_identity": request_identity,
                    "partner_type": partner_type,
                    "retry_count": 0,
                },
                replay_of_run_id=replay_of_run_id,
            )
            .on_conflict_do_nothing(
                constraint="uq_catalog_ingestion_runs_integration_idempotency"
            )
            .returning(CatalogIngestionRun.id)
        ).scalar_one_or_none()
        if run_id is not None:
            self.db.commit()
            run = self.db.get(CatalogIngestionRun, run_id)
            return run, True

        self.db.rollback()
        existing = self.db.execute(
            select(CatalogIngestionRun)
            .where(
                CatalogIngestionRun.integration_id == integration_id,
                CatalogIngestionRun.request_idempotency_key == idempotency_key,
            )
            .with_for_update()
        ).scalar_one()
        existing_identity = (existing.error_info or {}).get("request_identity")
        if existing_identity != request_identity:
            from app.exceptions.custom_exceptions import ConflictError

            raise ConflictError(
                "Idempotency-Key was already used with a different catalog connection identity."
            )
        return existing, False

    def get_run(
        self,
        integration_id: uuid.UUID,
        run_id: uuid.UUID,
        *,
        include_records: bool = False,
    ) -> CatalogIngestionRun | None:
        statement = select(CatalogIngestionRun).where(
            CatalogIngestionRun.integration_id == integration_id,
            CatalogIngestionRun.id == run_id,
        )
        if include_records:
            statement = statement.options(selectinload(CatalogIngestionRun.records))
        return self.db.execute(statement).scalar_one_or_none()

    def list_runs(
        self, integration_id: uuid.UUID, *, limit: int, offset: int
    ) -> tuple[list[CatalogIngestionRun], int]:
        base = select(CatalogIngestionRun).where(
            CatalogIngestionRun.integration_id == integration_id
        )
        total = self.db.scalar(select(func.count()).select_from(base.subquery())) or 0
        items = self.db.execute(
            base.order_by(CatalogIngestionRun.started_at.desc())
            .limit(limit)
            .offset(offset)
        ).scalars().all()
        return list(items), int(total)

    def list_quarantine(
        self,
        integration_id: uuid.UUID,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[CatalogIngestionRecord], int]:
        base = (
            select(CatalogIngestionRecord)
            .join(CatalogIngestionRun, CatalogIngestionRun.id == CatalogIngestionRecord.run_id)
            .where(
                CatalogIngestionRun.integration_id == integration_id,
                CatalogIngestionRecord.outcome_status.in_(("rejected", "failed")),
            )
        )
        total = self.db.scalar(select(func.count()).select_from(base.subquery())) or 0
        items = self.db.execute(
            base.order_by(
                CatalogIngestionRecord.created_at.desc(),
                CatalogIngestionRecord.record_index,
            )
            .limit(limit)
            .offset(offset)
        ).scalars().all()
        return list(items), int(total)

    def get_product_for_update(
        self, integration_id: uuid.UUID, external_product_id: str
    ) -> CatalogProduct | None:
        statement = (
            select(CatalogProduct)
            .where(
                CatalogProduct.integration_id == integration_id,
                CatalogProduct.external_product_id == external_product_id,
            )
            .options(
                selectinload(CatalogProduct.variants),
                selectinload(CatalogProduct.modifier_groups).selectinload(
                    ModifierGroup.options
                ),
            )
            .with_for_update(of=CatalogProduct)
        )
        return self.db.execute(statement).scalar_one_or_none()

    def get_category(
        self, integration_id: uuid.UUID, external_category_id: str
    ) -> CatalogCategory | None:
        return self.db.execute(
            select(CatalogCategory).where(
                CatalogCategory.integration_id == integration_id,
                CatalogCategory.external_category_id == external_category_id,
            )
        ).scalar_one_or_none()

    def list_products(
        self,
        integration_id: uuid.UUID,
        *,
        store_id: uuid.UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[list[CatalogProduct], int]:
        base = select(CatalogProduct).where(
            CatalogProduct.integration_id == integration_id
        )
        if store_id is not None:
            base = base.where(CatalogProduct.store_id == store_id)
        total = self.db.scalar(select(func.count()).select_from(base.subquery())) or 0
        items = self.db.execute(
            base.options(
                selectinload(CatalogProduct.variants),
                selectinload(CatalogProduct.modifier_groups).selectinload(
                    ModifierGroup.options
                ),
            )
            .order_by(CatalogProduct.name, CatalogProduct.external_product_id)
            .limit(limit)
            .offset(offset)
        ).scalars().all()
        return list(items), int(total)

    def health_counts(self, integration_id: uuid.UUID) -> dict[str, Any]:
        from datetime import datetime, timedelta, timezone

        since = datetime.now(timezone.utc) - timedelta(hours=24)
        products_count = self.db.scalar(
            select(func.count()).select_from(CatalogProduct).where(
                CatalogProduct.integration_id == integration_id
            )
        ) or 0
        runs_count = self.db.scalar(
            select(func.count()).select_from(CatalogIngestionRun).where(
                CatalogIngestionRun.integration_id == integration_id,
                CatalogIngestionRun.started_at >= since,
            )
        ) or 0
        rejected_count = self.db.scalar(
            select(func.count())
            .select_from(CatalogIngestionRecord)
            .join(CatalogIngestionRun)
            .where(
                CatalogIngestionRun.integration_id == integration_id,
                CatalogIngestionRecord.created_at >= since,
                CatalogIngestionRecord.outcome_status == "rejected",
            )
        ) or 0
        unmapped_count = self.db.scalar(
            select(func.count()).select_from(CatalogCategory).where(
                CatalogCategory.integration_id == integration_id,
                CatalogCategory.is_mapped.is_(False),
            )
        ) or 0
        return {
            "products_count": int(products_count),
            "runs_last_24_hours": int(runs_count),
            "rejected_records_last_24_hours": int(rejected_count),
            "unmapped_categories_count": int(unmapped_count),
        }
