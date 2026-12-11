"""PostgreSQL integration tests for the catalog ingestion service."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.catalog import (
    CatalogCategory,
    CatalogProduct,
    ProductVariant,
)
from app.models.catalog_ingestion import CatalogIngestionRecord, CatalogIngestionRun
from app.models.integration import Integration
from app.models.merchant import Merchant
from app.models.store import Store
from app.models.user import User
from app.models.webhook import Webhook
from app.models.webhook_delivery import WebhookDelivery
from app.schemas.catalog import (
    CanonicalAdapterError,
    CanonicalCatalogRecord,
    CanonicalProduct,
)
from app.schemas.catalog_ingestion import CatalogQuarantineItem
from app.services.catalog_ingestion_service import CatalogIngestionService


UTC = timezone.utc
CATALOG_TIME = datetime(2026, 12, 11, 10, 0, tzinfo=UTC)


def canonical_product(
    external_id: str = "item-1",
    *,
    updated_at: datetime | None = CATALOG_TIME,
    present: list[str] | None = None,
    **values: Any,
) -> CanonicalProduct:
    supplied = {
        "product_name": "Paneer Wrap",
        "description": "Fresh paneer wrap",
        "price_amount": Decimal("199.00"),
        "currency_code": "INR",
        "availability_status": "in_stock",
        "external_category_id": "wraps",
        "category_name": "Wraps",
        "source_updated_at": updated_at,
        "variants": [
            {
                "external_variant_id": "regular",
                "name": "Regular",
                "sku": "REG",
                "price_override": Decimal("199.00"),
                "availability": True,
            }
        ],
        "modifier_groups": [
            {
                "external_group_id": "extras",
                "name": "Extras",
                "minimum_selections": 0,
                "maximum_selections": 1,
                "is_required": False,
                "options": [
                    {
                        "external_option_id": "cheese",
                        "name": "Extra cheese",
                        "price_adjustment": Decimal("20.00"),
                        "availability": True,
                    }
                ],
            }
        ],
    }
    supplied.update(values)
    fields = present if present is not None else list(supplied)
    if present is not None:
        supplied = {field: value for field, value in supplied.items() if field in fields}
    return CanonicalProduct.model_validate(
        {
            "external_product_id": external_id,
            **supplied,
            "present_fields": fields,
        }
    )


def canonical_record(
    index: int,
    product: CanonicalProduct | None,
    *,
    raw: dict[str, Any] | None = None,
    errors: list[CanonicalAdapterError] | None = None,
) -> CanonicalCatalogRecord:
    return CanonicalCatalogRecord(
        record_index=index,
        raw_payload=raw or {"product_id": product.external_product_id if product else "bad-item"},
        product=product,
        adapter_errors=errors or [],
    )


class StubAdapter:
    def __init__(self, snapshots: list[Any], partner_type: str = "alpha"):
        self.partner_type = partner_type
        self.supported_schema_versions = {
            "alpha-v1" if partner_type == "alpha" else "beta-v2"
        }
        self.snapshots = snapshots
        self.calls = 0

    def normalize(self, payload: object) -> Any:
        self.calls += 1
        return self.snapshots.pop(0)


class StubClient:
    def __init__(self, endpoint: str, *, payload: Any, failure: Exception | None = None, **kwargs: Any):
        self.payload = payload
        self.failure = failure
        self.endpoint = endpoint

    def __enter__(self):
        return self

    def __exit__(self, *_: object):
        return None

    def get_json(self):
        if self.failure is not None:
            raise self.failure
        return SimpleNamespace(payload=self.payload)


class ClientFactory:
    def __init__(self, payload: Any = None, failures: list[Exception] | None = None):
        self.payload = payload or {"catalog": "fixture"}
        self.failures = list(failures or [])
        self.calls = 0

    def __call__(self, endpoint: str, **kwargs: Any):
        self.calls += 1
        failure = self.failures.pop(0) if self.failures else None
        return StubClient(endpoint, payload=self.payload, failure=failure, **kwargs)


def make_snapshot(
    records: list[CanonicalCatalogRecord],
    *,
    partner_type: str = "alpha",
    merchant_id: str = "external-merchant-1",
    store_id: str = "external-store-1",
    schema_version: str | None = None,
    catalog_updated_at: datetime | None = CATALOG_TIME,
) -> SimpleNamespace:
    return SimpleNamespace(
        external_merchant_id=merchant_id,
        external_store_id=store_id,
        schema_version=schema_version or ("alpha-v1" if partner_type == "alpha" else "beta-v2"),
        catalog_updated_at=catalog_updated_at,
        records=records,
    )


def partner_test_settings():
    return SimpleNamespace(
        PARTNER_ALPHA_CATALOG_URL="https://alpha.example.test/catalog",
        PARTNER_BETA_CATALOG_URL="https://beta.example.test/catalog",
        PARTNER_CONNECT_TIMEOUT_SECONDS=1.0,
        PARTNER_READ_TIMEOUT_SECONDS=2.0,
        PARTNER_WRITE_TIMEOUT_SECONDS=1.0,
        PARTNER_POOL_TIMEOUT_SECONDS=1.0,
        PARTNER_RESPONSE_MAX_BYTES=65536,
    )


def create_owner_context(db: Session):
    owner = User(
        email=f"{uuid.uuid4()}@example.test",
        hashed_password="catalog-test-hash",
        full_name="Catalog ingestion test",
    )
    db.add(owner)
    db.flush()
    integration = Integration(owner_id=owner.id, name="Catalog ingestion test")
    db.add(integration)
    db.flush()
    merchant = Merchant(
        owner_id=owner.id,
        external_merchant_id="external-merchant-1",
        name="Test Merchant",
    )
    db.add(merchant)
    db.flush()
    store = Store(
        merchant_id=merchant.id,
        external_store_id="external-store-1",
        name="Test Store",
        currency_code="INR",
    )
    db.add(store)
    db.flush()
    return owner, integration, merchant, store


def delete_owner(owner_id: uuid.UUID | None) -> None:
    if owner_id is None:
        return
    db = SessionLocal()
    try:
        db.execute(delete(User).where(User.id == owner_id))
        db.commit()
    finally:
        db.close()


def make_service(
    db: Session,
    adapter: StubAdapter,
    *,
    client_factory: ClientFactory | None = None,
    sleep=lambda _seconds: None,
    random_fn=lambda: 0.0,
) -> CatalogIngestionService:
    return CatalogIngestionService(
        db,
        adapter_resolver=lambda _partner: adapter,
        client_factory=client_factory or ClientFactory(),
        partner_settings=partner_test_settings(),
        sleep=sleep,
        random_fn=random_fn,
    )


def configure(
    db: Session,
    service: CatalogIngestionService,
    integration: Integration,
    merchant: Merchant,
    store: Store,
    partner_type: str = "alpha",
):
    return service.configure_connection(
        integration_id=integration.id,
        owner_id=integration.owner_id,
        merchant_id=merchant.id,
        store_id=store.id,
        partner_type=partner_type,
        is_enabled=True,
    )


def test_alpha_and_beta_catalogs_create_products_and_nested_children():
    for partner_type in ("alpha", "beta"):
        owner_id = None
        db = SessionLocal()
        try:
            owner, integration, merchant, store = create_owner_context(db)
            owner_id = owner.id
            adapter = StubAdapter(
                [
                    make_snapshot(
                        [canonical_record(0, canonical_product())],
                        partner_type=partner_type,
                    )
                ],
                partner_type=partner_type,
            )
            factory = ClientFactory()
            service = make_service(db, adapter, client_factory=factory)
            configure(db, service, integration, merchant, store, partner_type)

            run, reused = service.sync(
                integration_id=integration.id,
                owner_id=owner.id,
                idempotency_key=f"{partner_type}-create-{uuid.uuid4()}",
            )

            assert reused is False
            assert run.status == "completed"
            assert (run.successful_record_count, run.received_record_count) == (1, 1)
            product = db.scalar(
                select(CatalogProduct).where(
                    CatalogProduct.integration_id == integration.id,
                    CatalogProduct.external_product_id == "item-1",
                )
            )
            assert product is not None
            assert product.price_amount == Decimal("199.00")
            assert product.category is not None
            assert product.category.is_mapped is False
            assert len(product.variants) == 1
            assert len(product.modifier_groups) == 1
            assert product.modifier_groups[0].options[0].price_adjustment == Decimal("20.00")
        finally:
            db.rollback()
            db.close()
            delete_owner(owner_id)


@pytest.mark.parametrize(
    ("field", "expected_code"),
    [
        ("merchant_id", "merchant_identity_mismatch"),
        ("store_id", "store_identity_mismatch"),
        ("schema_version", "partner_schema_version_mismatch"),
    ],
)
def test_snapshot_identity_mismatch_fails_entire_run(field: str, expected_code: str):
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        values = {
            "records": [canonical_record(0, canonical_product())],
            "external_merchant_id": merchant.external_merchant_id,
            "external_store_id": store.external_store_id,
        }
        if field == "merchant_id":
            values["external_merchant_id"] = "another-merchant"
        elif field == "store_id":
            values["external_store_id"] = "another-store"
        snapshot_schema_version = (
            "alpha-v2" if field == "schema_version" else "alpha-v1"
        )
        adapter = StubAdapter([SimpleNamespace(
            schema_version=snapshot_schema_version,
            catalog_updated_at=CATALOG_TIME,
            **values,
        )])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)

        run, _ = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"identity-{field}-{uuid.uuid4()}",
        )

        assert run.status == "failed"
        assert run.error_info["error"]["code"] == expected_code
        assert run.received_record_count == 1
        assert run.rejected_record_count == 1
        quarantine, quarantine_total = service.repo.list_quarantine(
            integration.id,
            limit=20,
            offset=0,
        )
        assert quarantine_total == 1
        assert quarantine[0].run_id == run.id
        assert quarantine[0].validation_errors[0]["code"] == expected_code
        assert db.scalar(
            select(func.count()).select_from(CatalogProduct).where(
                CatalogProduct.integration_id == integration.id
            )
        ) == 0
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)




def test_registered_adapter_partner_type_mismatch_fails_entire_run():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        adapter = StubAdapter(
            [make_snapshot([canonical_record(0, canonical_product())])],
            partner_type="alpha",
        )
        adapter.supported_schema_versions = {"alpha-v1"}
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store, "alpha")
        adapter.partner_type = "beta"
        run, _ = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"identity-adapter-type-{uuid.uuid4()}",
        )

        assert run.status == "failed"
        assert run.error_info["error"]["code"] == "partner_type_mismatch"
        assert db.scalar(
            select(func.count()).select_from(CatalogProduct).where(
                CatalogProduct.integration_id == integration.id
            )
        ) == 0
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)

def test_partner_identity_metadata_is_required_not_inferred_from_connection():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        snapshot = SimpleNamespace(
            schema_version="alpha-v1",
            catalog_updated_at=CATALOG_TIME,
            records=[canonical_record(0, canonical_product())],
        )
        adapter = StubAdapter([snapshot])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        run, _ = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"identity-missing-{uuid.uuid4()}",
        )
        assert run.status == "failed"
        assert run.error_info["error"]["code"] == "snapshot_identity_metadata_missing"
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_partial_update_preserves_omitted_fields_and_children_and_clears_explicit_null():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        initial = canonical_product()
        updated_at = CATALOG_TIME + timedelta(minutes=1)
        partial = canonical_product(
            description=None,
            updated_at=updated_at,
            present=["description", "source_updated_at"],
        )
        adapter = StubAdapter([
            make_snapshot([canonical_record(0, initial)]),
            make_snapshot([canonical_record(0, partial)]),
        ])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)

        first, _ = service.sync(
            integration_id=integration.id, owner_id=owner.id,
            idempotency_key=f"first-{uuid.uuid4()}",
        )
        second, _ = service.sync(
            integration_id=integration.id, owner_id=owner.id,
            idempotency_key=f"second-{uuid.uuid4()}",
        )

        product = db.scalar(
            select(CatalogProduct).where(CatalogProduct.integration_id == integration.id)
        )
        assert first.status == second.status == "completed"
        assert product.description is None
        assert product.price_amount == Decimal("199.00")
        assert product.availability_status == "in_stock"
        assert len(product.variants) == 1
        assert len(product.modifier_groups) == 1
        assert product.source_updated_at == updated_at
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_explicit_empty_child_collections_clear_children_but_omitted_collections_preserve_them():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        initial = canonical_product()
        omitted_children = canonical_product(
            description="Text only",
            updated_at=CATALOG_TIME + timedelta(minutes=1),
            present=["description", "source_updated_at"],
        )
        empty_children = canonical_product(
            description="No child configuration",
            updated_at=CATALOG_TIME + timedelta(minutes=2),
            variants=[],
            modifier_groups=[],
            present=["description", "source_updated_at", "variants", "modifier_groups"],
        )
        adapter = StubAdapter([
            make_snapshot([canonical_record(0, initial)]),
            make_snapshot([canonical_record(0, omitted_children)]),
            make_snapshot([canonical_record(0, empty_children)]),
        ])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        for index in range(3):
            service.sync(
                integration_id=integration.id, owner_id=owner.id,
                idempotency_key=f"children-{index}-{uuid.uuid4()}",
            )
        product = db.scalar(
            select(CatalogProduct).where(CatalogProduct.integration_id == integration.id)
        )
        db.expire(product, ["variants", "modifier_groups"])
        assert product.variants == []
        assert product.modifier_groups == []
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)




def test_omitted_child_availability_preserves_existing_value_and_child_identity():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        initial = canonical_product()
        updated = canonical_product(
            updated_at=CATALOG_TIME + timedelta(minutes=1),
            variants=[
                {
                    "external_variant_id": "regular",
                    "name": "Regular",
                    "price_override": Decimal("205.00"),
                }
            ],
            modifier_groups=[
                {
                    "external_group_id": "extras",
                    "name": "Extras",
                }
            ],
            present=[
                "source_updated_at",
                "variants",
                "modifier_groups",
            ],
        )
        adapter = StubAdapter([
            make_snapshot([canonical_record(0, initial)]),
            make_snapshot([canonical_record(0, updated)]),
        ])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"child-source-first-{uuid.uuid4()}",
        )
        product = db.scalar(
            select(CatalogProduct).where(
                CatalogProduct.integration_id == integration.id
            )
        )
        old_variant_id = product.variants[0].id
        old_group_id = product.modifier_groups[0].id
        old_option_id = product.modifier_groups[0].options[0].id

        run, _ = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"child-source-second-{uuid.uuid4()}",
        )
        db.expire(product, ["variants", "modifier_groups"])
        assert run.status == "completed"
        assert product.variants[0].id == old_variant_id
        assert product.variants[0].is_available is True
        assert product.modifier_groups[0].id == old_group_id
        assert product.modifier_groups[0].options[0].id == old_option_id
        assert product.modifier_groups[0].options[0].is_available is True
        persisted_state = service._persisted_state(product)
        assert service._hash_state(persisted_state) == product.content_hash
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)

def test_out_of_order_updates_and_equal_timestamp_conflicts_are_not_applied():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        initial = canonical_product()
        newer_time = CATALOG_TIME + timedelta(minutes=2)
        old = canonical_product(
            product_name="Old overwrite",
            updated_at=CATALOG_TIME - timedelta(minutes=1),
            present=["product_name", "source_updated_at"],
        )
        newer = canonical_product(
            product_name="Newest",
            updated_at=newer_time,
            present=["product_name", "source_updated_at"],
        )
        equal_conflict = canonical_product(
            product_name="Conflicting same-version name",
            updated_at=newer_time,
            present=["product_name", "source_updated_at"],
        )
        adapter = StubAdapter([
            make_snapshot([canonical_record(0, initial)]),
            make_snapshot([canonical_record(0, old)]),
            make_snapshot([canonical_record(0, newer)]),
            make_snapshot([canonical_record(0, equal_conflict)]),
        ])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        runs = []
        for index in range(4):
            run, _ = service.sync(
                integration_id=integration.id,
                owner_id=owner.id,
                idempotency_key=f"version-{index}-{uuid.uuid4()}",
            )
            runs.append(run)
        product = db.scalar(
            select(CatalogProduct).where(CatalogProduct.integration_id == integration.id)
        )
        records = db.scalars(
            select(CatalogIngestionRecord).where(
                CatalogIngestionRecord.run_id == runs[1].id
            )
        ).all()
        assert runs[1].skipped_record_count == 1
        assert records[0].outcome_status == "stale"
        assert product.name == "Newest"
        assert runs[3].rejected_record_count == 1
        assert product.source_updated_at == newer_time
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)




def test_equal_timestamp_and_identical_effective_content_is_unchanged():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        product = canonical_product()
        adapter = StubAdapter([
            make_snapshot([canonical_record(0, product)]),
            make_snapshot([canonical_record(0, product)]),
        ])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        first, _ = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"same-version-first-{uuid.uuid4()}",
        )
        stored = db.scalar(
            select(CatalogProduct).where(
                CatalogProduct.integration_id == integration.id
            )
        )
        product_id = stored.id
        content_hash = stored.content_hash

        second, _ = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"same-version-second-{uuid.uuid4()}",
        )
        outcome = db.scalar(
            select(CatalogIngestionRecord).where(
                CatalogIngestionRecord.run_id == second.id,
                CatalogIngestionRecord.record_index == 0,
            )
        )
        db.expire(stored)
        assert first.status == second.status == "completed"
        assert second.successful_record_count == 1
        assert outcome.outcome_status == "unchanged"
        assert stored.id == product_id
        assert stored.content_hash == content_hash
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)

def test_duplicate_identical_is_skipped_and_conflicting_duplicates_have_no_winner():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        valid = canonical_product()
        identical_duplicate = canonical_record(
            1,
            None,
            raw={"product_id": "item-1", "duplicate": "identical"},
            errors=[
                CanonicalAdapterError(
                    code="duplicate_identical_product",
                    message="An identical duplicate was skipped.",
                    field="external_product_id",
                )
            ],
        )
        adapter = StubAdapter([
            make_snapshot([
                canonical_record(0, valid),
                identical_duplicate,
            ]),
        ])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        run, _ = service.sync(
            integration_id=integration.id, owner_id=owner.id,
            idempotency_key=f"dupe-identical-{uuid.uuid4()}",
        )
        assert run.successful_record_count == 1
        assert run.skipped_record_count == 1
        assert db.scalar(
            select(func.count()).select_from(CatalogProduct).where(
                CatalogProduct.integration_id == integration.id
            )
        ) == 1
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)

    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        first = canonical_product()
        conflicting = canonical_record(
            1,
            None,
            raw={"product_id": "item-1", "name": "Different"},
            errors=[
                CanonicalAdapterError(
                    code="conflicting_duplicate_product",
                    message="Conflicting identifier.",
                    field="external_product_id",
                )
            ],
        )
        adapter = StubAdapter([
            make_snapshot([
                canonical_record(0, first),
                conflicting,
            ])
        ])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        run, _ = service.sync(
            integration_id=integration.id, owner_id=owner.id,
            idempotency_key=f"dupe-conflict-{uuid.uuid4()}",
        )
        assert run.successful_record_count == 0
        assert run.rejected_record_count == 2
        assert db.scalar(
            select(func.count()).select_from(CatalogProduct).where(
                CatalogProduct.integration_id == integration.id
            )
        ) == 0
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_invalid_adapter_record_is_quarantined_without_blocking_valid_product():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        rejected = canonical_record(
            0,
            None,
            raw={"product_id": "bad-price", "price": "NaN"},
            errors=[
                CanonicalAdapterError(
                    code="invalid_price",
                    message="Partner price is malformed.",
                    field="price_amount",
                )
            ],
        )
        valid = canonical_record(1, canonical_product("good-item"))
        adapter = StubAdapter([make_snapshot([rejected, valid])])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        run, _ = service.sync(
            integration_id=integration.id, owner_id=owner.id,
            idempotency_key=f"quarantine-{uuid.uuid4()}",
        )
        assert run.status == "completed_with_errors"
        assert run.rejected_record_count == 1
        assert run.successful_record_count == 1
        rejected_row = db.scalar(
            select(CatalogIngestionRecord).where(
                CatalogIngestionRecord.run_id == run.id,
                CatalogIngestionRecord.record_index == 0,
            )
        )
        assert rejected_row.outcome_status == "rejected"
        assert rejected_row.validation_errors[0]["code"] == "invalid_price"
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_unknown_product_availability_is_persisted_as_unknown():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        product = canonical_product(
            availability_status="unknown",
        )
        adapter = StubAdapter([make_snapshot([canonical_record(0, product)])])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        run, _ = service.sync(
            integration_id=integration.id, owner_id=owner.id,
            idempotency_key=f"unknown-stock-{uuid.uuid4()}",
        )
        stored = db.scalar(select(CatalogProduct).where(CatalogProduct.integration_id == integration.id))
        assert run.status == "completed"
        assert stored.availability_status == "unknown"
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_idempotency_returns_existing_run_and_rejects_conflicting_connection_reuse():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        adapter = StubAdapter([make_snapshot([canonical_record(0, canonical_product())])])
        factory = ClientFactory()
        service = make_service(db, adapter, client_factory=factory)
        configure(db, service, integration, merchant, store)
        key = f"idempotent-{uuid.uuid4()}"
        first, created = service.sync(
            integration_id=integration.id, owner_id=owner.id, idempotency_key=key
        )
        second, reused = service.sync(
            integration_id=integration.id, owner_id=owner.id, idempotency_key=key
        )
        assert created is False and reused is True
        assert first.id == second.id
        assert factory.calls == 1

        other_adapter = StubAdapter([], partner_type="beta")
        service.adapter_resolver = lambda _partner: other_adapter
        service.configure_connection(
            integration_id=integration.id,
            owner_id=owner.id,
            merchant_id=merchant.id,
            store_id=store.id,
            partner_type="beta",
        )
        from app.exceptions.custom_exceptions import ConflictError

        with pytest.raises(ConflictError):
            service.sync(
                integration_id=integration.id, owner_id=owner.id, idempotency_key=key
            )
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_completion_notification_is_written_to_existing_outbox_in_same_transaction():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        webhook = Webhook(
            integration_id=integration.id,
            target_url="https://subscriber.example.test",
            event_type="catalog.sync.completed",
            signing_secret="test-encrypted-placeholder",
            is_active=True,
        )
        db.add(webhook)
        db.flush()
        adapter = StubAdapter([make_snapshot([canonical_record(0, canonical_product())])])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        run, _ = service.sync(
            integration_id=integration.id, owner_id=owner.id,
            idempotency_key=f"outbox-{uuid.uuid4()}",
        )
        deliveries = db.scalars(
            select(WebhookDelivery).where(WebhookDelivery.webhook_id == webhook.id)
        ).all()
        assert run.status == "completed"
        assert len(deliveries) == 1
        assert deliveries[0].event_type == "catalog.sync.completed"
        assert deliveries[0].payload["run_id"] == str(run.id)
        assert "raw_catalog_snapshot" not in deliveries[0].payload
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_retry_classification_retries_transient_and_rate_limit_but_not_401(monkeypatch):
    class RetryError(Exception):
        def __init__(self, classification, retry_after_seconds=None):
            self.classification = classification
            self.retry_after_seconds = retry_after_seconds

    from app.core.config import settings

    monkeypatch.setattr(settings, "CATALOG_SYNC_MAX_ATTEMPTS", 3)
    monkeypatch.setattr(settings, "CATALOG_SYNC_RETRY_BASE_DELAY_SECONDS", 0.25)
    monkeypatch.setattr(settings, "CATALOG_SYNC_RETRY_MAX_DELAY_SECONDS", 1.0)
    delays = []
    adapter = StubAdapter([])
    factory = ClientFactory(
        failures=[
            RetryError("transient"),
            RetryError("rate_limited", retry_after_seconds=0.4),
            RetryError("authentication_failure"),
        ]
    )
    db = SessionLocal()
    try:
        service = make_service(
            db, adapter, client_factory=factory,
            sleep=delays.append, random_fn=lambda: 0.5,
        )
        with pytest.raises(RetryError) as failed:
            service._fetch_with_retries("alpha")
        assert factory.calls == 3
        assert len(delays) == 2
        assert delays[1] >= 0.4
        assert getattr(failed.value, "catalog_retry_count", 0) == 2
    finally:
        db.close()




def test_terminal_partner_failure_persists_retry_count_in_failed_run(monkeypatch):
    class RetryError(Exception):
        def __init__(self, classification):
            self.classification = classification
            self.retry_after_seconds = None

    from app.core.config import settings

    monkeypatch.setattr(settings, "CATALOG_SYNC_MAX_ATTEMPTS", 3)
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        adapter = StubAdapter([])
        factory = ClientFactory(
            failures=[
                RetryError("transient"),
                RetryError("transient"),
                RetryError("authentication_failure"),
            ]
        )
        service = make_service(
            db,
            adapter,
            client_factory=factory,
            sleep=lambda _seconds: None,
            random_fn=lambda: 0.0,
        )
        configure(db, service, integration, merchant, store)
        run, _ = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"retry-exhausted-{uuid.uuid4()}",
        )
        assert run.status == "failed"
        assert run.error_info["retry_count"] == 2
        assert factory.calls == 3
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_store_cannot_be_connected_to_two_integrations_and_external_ids_are_required():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        adapter = StubAdapter([])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)

        second_integration = Integration(
            owner_id=owner.id,
            name="Second integration",
        )
        db.add(second_integration)
        db.flush()

        from app.exceptions.custom_exceptions import ConflictError, ValidationAppError

        with pytest.raises(ConflictError):
            service.configure_connection(
                integration_id=second_integration.id,
                owner_id=owner.id,
                merchant_id=merchant.id,
                store_id=store.id,
                partner_type="alpha",
            )

        third_integration = Integration(
            owner_id=owner.id,
            name="Third integration",
        )
        db.add(third_integration)
        db.flush()
        merchant.external_merchant_id = "   "
        with pytest.raises(ValidationAppError):
            service.configure_connection(
                integration_id=third_integration.id,
                owner_id=owner.id,
                merchant_id=merchant.id,
                store_id=store.id,
                partner_type="alpha",
            )
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)

def test_retry_exhaustion_is_deterministic_and_does_not_sleep_after_last_attempt(monkeypatch):
    class RetryError(Exception):
        classification = "transient"
        retry_after_seconds = None

    from app.core.config import settings

    monkeypatch.setattr(settings, "CATALOG_SYNC_MAX_ATTEMPTS", 2)
    delays = []
    factory = ClientFactory(failures=[RetryError(), RetryError()])
    db = SessionLocal()
    try:
        service = make_service(
            db, StubAdapter([]), client_factory=factory, sleep=delays.append,
            random_fn=lambda: 0.0,
        )
        with pytest.raises(RetryError):
            service._fetch_with_retries("alpha")
        assert factory.calls == 2
        assert len(delays) == 1
    finally:
        db.close()


def test_failed_database_commit_rolls_back_products_and_outbox_but_persists_failed_run(
    monkeypatch,
):
    owner_id = None
    db = SessionLocal()
    commit_count = 0
    original_commit = db.commit

    def fail_final_commit():
        nonlocal commit_count
        commit_count += 1
        if commit_count == 2:
            raise RuntimeError("injected transaction failure")
        return original_commit()

    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        webhook = Webhook(
            integration_id=integration.id,
            target_url="https://subscriber.example.test",
            event_type="catalog.sync.completed",
            signing_secret="test-encrypted-placeholder",
            is_active=True,
        )
        db.add(webhook)
        db.flush()
        adapter = StubAdapter([make_snapshot([canonical_record(0, canonical_product())])])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        monkeypatch.setattr(db, "commit", fail_final_commit)
        run, _ = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"atomic-failure-{uuid.uuid4()}",
        )
        assert commit_count == 3
        assert run.status == "failed"
        assert run.error_info["error"]["code"] == "database_transaction_failed"
        assert run.received_record_count == 1
        assert run.successful_record_count == 0
        assert run.rejected_record_count == 0
        assert run.skipped_record_count == 0
        assert run.failed_record_count == 1
        failed_record = db.scalar(
            select(CatalogIngestionRecord).where(
                CatalogIngestionRecord.run_id == run.id,
                CatalogIngestionRecord.record_index == 0,
            )
        )
        assert failed_record.outcome_status == "failed"
        assert failed_record.validation_errors[0]["code"] == "database_transaction_failed"
        assert db.scalar(
            select(func.count()).select_from(CatalogProduct).where(
                CatalogProduct.integration_id == integration.id
            )
        ) == 0
        assert db.scalar(
            select(func.count()).select_from(WebhookDelivery).where(
                WebhookDelivery.webhook_id == webhook.id
            )
        ) == 0
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_unknown_child_availability_is_quarantined_instead_of_inferred_available():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        product = canonical_product(
            variants=[
                {
                    "external_variant_id": "regular",
                    "name": "Regular",
                    "price_override": Decimal("199.00"),
                    "availability": None,
                }
            ],
            present=[
                "product_name", "description", "price_amount", "currency_code",
                "availability_status", "external_category_id", "category_name",
                "source_updated_at", "variants", "modifier_groups",
            ],
        )
        adapter = StubAdapter([make_snapshot([canonical_record(0, product)])])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        run, _ = service.sync(
            integration_id=integration.id, owner_id=owner.id,
            idempotency_key=f"unknown-child-{uuid.uuid4()}",
        )
        stored = db.scalar(
            select(CatalogProduct).where(
                CatalogProduct.integration_id == integration.id
            )
        )
        if ProductVariant.__table__.c.is_available.nullable:
            assert run.status == "completed"
            assert run.successful_record_count == 1
            assert stored is not None
            assert stored.variants[0].is_available is None
        else:
            assert run.status == "completed_with_errors"
            assert run.rejected_record_count == 1
            assert stored is None
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_concurrent_conflicting_newer_updates_are_serialized_by_postgres_row_lock():
    owner_id = None
    setup_db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(setup_db)
        owner_id = owner.id
        base_adapter = StubAdapter([make_snapshot([canonical_record(0, canonical_product())])])
        base_service = make_service(setup_db, base_adapter)
        configure(setup_db, base_service, integration, merchant, store)
        first, _ = base_service.sync(
            integration_id=integration.id, owner_id=owner.id,
            idempotency_key=f"concurrency-base-{uuid.uuid4()}",
        )
        assert first.status == "completed"
    finally:
        setup_db.close()

    barrier = threading.Barrier(2)
    later = CATALOG_TIME + timedelta(minutes=5)
    outputs = []

    def concurrent_sync(name: str, amount: Decimal):
        db = SessionLocal()
        try:
            product = canonical_product(
                product_name=name,
                price_amount=amount,
                updated_at=later,
                present=["product_name", "price_amount", "source_updated_at"],
            )
            adapter = StubAdapter([make_snapshot([canonical_record(0, product)])])

            class BarrierClient(StubClient):
                def get_json(self):
                    barrier.wait(timeout=10)
                    return SimpleNamespace(payload={"fixture": True})

            class BarrierFactory:
                def __call__(self, endpoint, **kwargs):
                    return BarrierClient(endpoint, payload={"fixture": True})

            service = CatalogIngestionService(
                db,
                adapter_resolver=lambda _partner: adapter,
                client_factory=BarrierFactory(),
                partner_settings=partner_test_settings(),
            )
            run, _ = service.sync(
                integration_id=integration.id,
                owner_id=owner.id,
                idempotency_key=f"concurrency-{name}-{uuid.uuid4()}",
            )
            return run.status, run.successful_record_count, run.rejected_record_count
        finally:
            db.close()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(concurrent_sync, "First concurrent update", Decimal("210.00")),
                pool.submit(concurrent_sync, "Second concurrent update", Decimal("220.00")),
            ]
            outputs = [future.result(timeout=20) for future in futures]

        successful = sum(item[1] for item in outputs)
        rejected = sum(item[2] for item in outputs)
        assert successful == 1
        assert rejected == 1

        check_db = SessionLocal()
        try:
            product = check_db.scalar(
                select(CatalogProduct).where(
                    CatalogProduct.integration_id == integration.id,
                    CatalogProduct.external_product_id == "item-1",
                )
            )
            assert product.price_amount in {Decimal("210.00"), Decimal("220.00")}
        finally:
            check_db.close()
    finally:
        delete_owner(owner_id)


def test_merchant_ownership_and_store_merchant_association_are_enforced():
    owner_id = None
    other_owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        other_owner, _other_integration, other_merchant, other_store = create_owner_context(db)
        other_owner_id = other_owner.id
        service = make_service(db, StubAdapter([]))
        from app.exceptions.custom_exceptions import NotFoundError, ValidationAppError

        with pytest.raises(NotFoundError):
            service.configure_connection(
                integration_id=integration.id,
                owner_id=owner.id,
                merchant_id=other_merchant.id,
                store_id=store.id,
                partner_type="alpha",
            )
        with pytest.raises(ValidationAppError):
            service.configure_connection(
                integration_id=integration.id,
                owner_id=owner.id,
                merchant_id=merchant.id,
                store_id=other_store.id,
                partner_type="alpha",
            )
        assert other_owner.id != owner.id
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)
        delete_owner(other_owner_id)


def test_replay_creates_a_linked_new_run_and_is_idempotent():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        snapshot = make_snapshot([canonical_record(0, canonical_product())])
        adapter = StubAdapter([snapshot, snapshot])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        original, _ = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"replay-source-{uuid.uuid4()}",
        )
        assert original.raw_catalog_snapshot
        original.error_info = {
            **(original.error_info or {}),
            "retry_not_before": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
            "retry_deferred": True,
        }
        db.add(original)
        db.commit()

        # A stored snapshot requires no partner request, so a Retry-After
        # restriction must not block its local replay.
        replayed, reused = service.replay(
            integration_id=integration.id,
            owner_id=owner.id,
            run_id=original.id,
        )
        replay_again, reused_again = service.replay(
            integration_id=integration.id,
            owner_id=owner.id,
            run_id=original.id,
        )

        assert original.status == "completed"
        assert replayed.status == "completed"
        assert replayed.replay_of_run_id == original.id
        assert replayed.id != original.id
        assert reused is False
        assert reused_again is True
        assert replay_again.id == replayed.id
        assert db.get(CatalogIngestionRun, original.id).status == "completed"
        assert db.scalar(
            select(func.count()).select_from(CatalogIngestionRecord).where(
                CatalogIngestionRecord.run_id == original.id
            )
        ) == 1
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_transport_failed_run_can_be_replayed_with_a_fresh_bounded_partner_fetch(monkeypatch):
    class AuthenticationFailure(Exception):
        classification = "authentication_failure"
        retry_after_seconds = None

    from app.core.config import settings

    monkeypatch.setattr(settings, "CATALOG_SYNC_MAX_ATTEMPTS", 2)
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        snapshot = make_snapshot([canonical_record(0, canonical_product())])
        adapter = StubAdapter([snapshot])
        factory = ClientFactory(failures=[AuthenticationFailure()])
        service = make_service(db, adapter, client_factory=factory)
        configure(db, service, integration, merchant, store)

        failed, _ = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"transport-failed-{uuid.uuid4()}",
        )
        assert failed.status == "failed"
        assert failed.raw_catalog_snapshot == {}

        replayed, reused = service.replay(
            integration_id=integration.id,
            owner_id=owner.id,
            run_id=failed.id,
        )
        assert reused is False
        assert replayed.status == "completed"
        assert replayed.replay_of_run_id == failed.id
        assert factory.calls == 2
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_quarantine_query_returns_only_rejected_or_failed_audit_records():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        rejected = canonical_record(
            0,
            None,
            raw={"product_id": "invalid"},
            errors=[
                CanonicalAdapterError(
                    code="invalid_price",
                    message="Amount is not decimal.",
                    field="price_amount",
                )
            ],
        )
        adapter = StubAdapter([
            make_snapshot([
                rejected,
                canonical_record(1, canonical_product("valid-item")),
            ])
        ])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        run, _ = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"quarantine-query-{uuid.uuid4()}",
        )
        items, total = service.repo.list_quarantine(
            integration.id, limit=20, offset=0
        )

        assert total == 1
        assert len(items) == 1
        assert items[0].run_id == run.id
        assert items[0].external_product_id == "invalid"
        assert items[0].validation_errors[0]["code"] == "invalid_price"
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_adapter_errors_and_malformed_record_are_audited_without_raw_payload_in_quarantine_response():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        malformed = canonical_record(
            0,
            None,
            raw={"sku": "broken", "price": "raw-value"},
            errors=[
                CanonicalAdapterError(
                    code="malformed_nested_structure",
                    message="Nested amount must be an object.",
                    field="amount",
                )
            ],
        )
        adapter = StubAdapter([make_snapshot([malformed])])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        run, _ = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"malformed-{uuid.uuid4()}",
        )
        items, _ = service.repo.list_quarantine(integration.id, limit=20, offset=0)
        assert run.status == "completed_with_errors"
        assert items[0].validation_errors[0]["code"] == "malformed_nested_structure"
        response = CatalogQuarantineItem(
            run_id=items[0].run_id,
            record_index=items[0].record_index,
            external_product_id=items[0].external_product_id,
            outcome_status=items[0].outcome_status,
            error_codes=[
                error["code"] for error in items[0].validation_errors
            ],
            validation_errors=items[0].validation_errors,
            processing_started_at=items[0].processing_started_at,
            processing_completed_at=items[0].processing_completed_at,
            created_at=items[0].created_at,
        )
        assert "raw_record" not in response.model_dump()
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)



@pytest.mark.parametrize("partner_type", ["alpha", "beta"])
def test_real_partner_adapter_and_http_client_ingest_into_postgres(partner_type: str):
    pytest.importorskip("app.partners.registry")
    import httpx
    from app.partners.client import PartnerHttpClient
    from app.partners.registry import get_partner_adapter

    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        updated = "2026-12-11T10:00:00Z"
        if partner_type == "alpha":
            payload = {
                "merchant_id": merchant.external_merchant_id,
                "store_id": store.external_store_id,
                "schema_version": "alpha-v1",
                "catalog_updated_at": updated,
                "items": [
                    {
                        "product_id": "real-alpha-product",
                        "product_name": "Alpha Test Burger",
                        "description": "Real Alpha adapter payload",
                        "product_price": "149.00",
                        "currency": "INR",
                        "stock_status": "in_stock",
                        "category_code": "burgers",
                        "category_name": "Burgers",
                        "updated_at": updated,
                        "variants": [
                            {
                                "variant_id": "alpha-regular",
                                "variant_name": "Regular",
                                "product_price": "149.00",
                                "stock_status": "in_stock",
                            }
                        ],
                        "modifier_groups": [
                            {
                                "group_id": "alpha-extras",
                                "group_name": "Extras",
                                "required": False,
                                "min_selections": 0,
                                "max_selections": 1,
                                "options": [
                                    {
                                        "option_id": "alpha-cheese",
                                        "option_name": "Cheese",
                                        "price_adjustment": "15.00",
                                        "stock_status": "in_stock",
                                    }
                                ],
                            }
                        ],
                    }
                ],
            }
        else:
            payload = {
                "merchant": {"id": merchant.external_merchant_id},
                "location": {
                    "id": store.external_store_id,
                    "currency": "INR",
                },
                "catalog": {
                    "version": "beta-v2",
                    "updated_at": updated,
                    "products": [
                        {
                            "item": {
                                "sku": "real-beta-product",
                                "label": "Beta Test Wrap",
                                "details": "Real Beta adapter payload",
                            },
                            "amount": {"value": "179.00", "currency": "INR"},
                            "availability": {"state": "available"},
                            "taxonomy": {"code": "wraps", "label": "Wraps"},
                            "updated": updated,
                            "variants": [
                                {
                                    "variant": {
                                        "sku": "beta-regular",
                                        "label": "Regular",
                                    },
                                    "amount": {
                                        "value": "179.00",
                                        "currency": "INR",
                                    },
                                    "availability": {"state": "available"},
                                }
                            ],
                            "modifier_sets": [
                                {
                                    "selection": {
                                        "code": "beta-extras",
                                        "label": "Extras",
                                        "required": False,
                                        "min": 0,
                                        "max": 1,
                                    },
                                    "choices": [
                                        {
                                            "option": {
                                                "code": "beta-cheese",
                                                "label": "Cheese",
                                            },
                                            "surcharge": {
                                                "value": "12.00",
                                                "currency": "INR",
                                            },
                                            "availability": {"state": "available"},
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                },
            }

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json=payload,
                headers={"Content-Type": "application/json"},
            )

        def client_factory(url: str, **kwargs: Any):
            return PartnerHttpClient(
                url,
                transport=httpx.MockTransport(handler),
                **kwargs,
            )

        service = CatalogIngestionService(
            db,
            adapter_resolver=get_partner_adapter,
            client_factory=client_factory,
            partner_settings=SimpleNamespace(
                PARTNER_ALPHA_CATALOG_URL="https://alpha.example.test/catalog",
                PARTNER_BETA_CATALOG_URL="https://beta.example.test/catalog",
                PARTNER_CONNECT_TIMEOUT_SECONDS=1.0,
                PARTNER_READ_TIMEOUT_SECONDS=2.0,
                PARTNER_WRITE_TIMEOUT_SECONDS=1.0,
                PARTNER_POOL_TIMEOUT_SECONDS=1.0,
                PARTNER_RESPONSE_MAX_BYTES=65536,
            ),
        )
        configure(db, service, integration, merchant, store, partner_type)
        run, reused = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"real-adapter-{partner_type}-{uuid.uuid4()}",
        )

        expected_id = (
            "real-alpha-product"
            if partner_type == "alpha"
            else "real-beta-product"
        )
        expected_price = (
            Decimal("149.00") if partner_type == "alpha" else Decimal("179.00")
        )
        assert reused is False
        assert run.status == "completed"
        assert run.received_record_count == 1
        assert run.successful_record_count == 1
        assert len(run.payload_hash) == 64
        product = db.scalar(
            select(CatalogProduct).where(
                CatalogProduct.integration_id == integration.id,
                CatalogProduct.external_product_id == expected_id,
            )
        )
        assert product is not None
        assert product.price_amount == expected_price
        assert product.currency_code == "INR"
        assert product.source_updated_at == CATALOG_TIME
        assert product.variants[0].is_available is True
        assert product.modifier_groups[0].options[0].is_available is True
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)



@pytest.mark.parametrize(
    ("partner_type", "merchant_external_id", "store_external_id"),
    [
        ("alpha", "merchant-alpha-01", "store-alpha-01"),
        ("beta", "merchant-beta-01", "store-beta-01"),
    ],
)
def test_local_partner_simulator_catalog_ingests_into_postgres(
    partner_type: str,
    merchant_external_id: str,
    store_external_id: str,
):
    pytest.importorskip("app.partners.simulator_api")
    import httpx
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.partners.client import PartnerHttpClient
    from app.partners.registry import get_partner_adapter

    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        merchant.external_merchant_id = merchant_external_id
        store.external_store_id = store_external_id
        db.flush()

        with TestClient(create_app()) as simulator_client:
            def in_process_handler(request: httpx.Request) -> httpx.Response:
                simulated = simulator_client.get(request.url.path)
                return httpx.Response(
                    status_code=simulated.status_code,
                    headers={
                        "Content-Type": simulated.headers.get(
                            "content-type", "application/json"
                        )
                    },
                    content=simulated.content,
                    request=request,
                )

            def client_factory(url: str, **kwargs: Any):
                return PartnerHttpClient(
                    url,
                    transport=httpx.MockTransport(in_process_handler),
                    **kwargs,
                )

            service = CatalogIngestionService(
                db,
                adapter_resolver=get_partner_adapter,
                client_factory=client_factory,
                partner_settings=SimpleNamespace(
                    PARTNER_ALPHA_CATALOG_URL=(
                        "http://127.0.0.1:8000/demo/partners/alpha/catalog"
                    ),
                    PARTNER_BETA_CATALOG_URL=(
                        "http://127.0.0.1:8000/demo/partners/beta/catalog"
                    ),
                    PARTNER_CONNECT_TIMEOUT_SECONDS=1.0,
                    PARTNER_READ_TIMEOUT_SECONDS=2.0,
                    PARTNER_WRITE_TIMEOUT_SECONDS=1.0,
                    PARTNER_POOL_TIMEOUT_SECONDS=1.0,
                    PARTNER_RESPONSE_MAX_BYTES=1_048_576,
                ),
            )
            configure(db, service, integration, merchant, store, partner_type)
            run, reused = service.sync(
                integration_id=integration.id,
                owner_id=owner.id,
                idempotency_key=f"simulator-{partner_type}-{uuid.uuid4()}",
            )

        assert reused is False
        assert run.received_record_count == 3
        expected_rejected = 0 if ProductVariant.__table__.c.is_available.nullable else (
            2 if partner_type == "alpha" else 1
        )
        assert run.rejected_record_count == expected_rejected
        assert run.successful_record_count == 3 - expected_rejected
        assert run.status == (
            "completed" if expected_rejected == 0 else "completed_with_errors"
        )
        products = db.scalars(
            select(CatalogProduct)
            .where(CatalogProduct.integration_id == integration.id)
            .order_by(CatalogProduct.external_product_id)
        ).all()
        assert len(products) == 3 - expected_rejected
        assert all(product.content_hash and len(product.content_hash) == 64 for product in products)
        assert all(
            product.category is None or product.category.is_mapped is False
            for product in products
        )
        if ProductVariant.__table__.c.is_available.nullable:
            product_with_modifier = next(
                product for product in products if product.modifier_groups
            )
            assert product_with_modifier.modifier_groups[0].options[0].is_available is None
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)



def test_custom_catalog_metrics_are_valid_prometheus_exposition(monkeypatch):
    from prometheus_client.parser import text_string_to_metric_families

    import app.routes.v1.metrics as metrics_routes

    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        service = make_service(db, StubAdapter([]))
        configure(db, service, integration, merchant, store)

        run = CatalogIngestionRun(
            integration_id=integration.id,
            request_idempotency_key=f"metrics-{uuid.uuid4()}",
            partner_schema_version="alpha-v1",
            raw_catalog_snapshot={"fixture": "catalog"},
            payload_hash="a" * 64,
            status="completed_with_errors",
            received_record_count=1,
            rejected_record_count=1,
            error_info={
                "partner_type": "alpha",
                "retry_count": 2,
            },
        )
        category = CatalogCategory(
            integration_id=integration.id,
            external_category_id="metrics-unmapped",
            name="Partner-only category",
            canonical_category_key=None,
            is_mapped=False,
        )
        db.add_all([run, category])
        db.flush()
        db.add(
            CatalogIngestionRecord(
                run_id=run.id,
                record_index=0,
                external_product_id="metrics-product",
                raw_record={"product_id": "metrics-product"},
                outcome_status="rejected",
                validation_errors=[
                    {
                        "code": "invalid_price",
                        "message": "Invalid price.",
                    }
                ],
            )
        )
        db.commit()

        monkeypatch.setattr(
            metrics_routes,
            "get_delivery_queue",
            lambda: SimpleNamespace(count=0),
        )
        response = metrics_routes.metrics(token=None, db=db)
        exposition = response.body.decode("utf-8")
        families = list(text_string_to_metric_families(exposition))
        samples = {
            sample.name: sample
            for family in families
            for sample in family.samples
        }

        assert "integrationhub_catalog_ingestion_runs_total" in samples
        assert samples["integrationhub_catalog_ingestion_runs_total"].labels == {
            "partner_type": "alpha",
            "status": "completed_with_errors",
        }
        assert "integrationhub_catalog_ingestion_records_total" in samples
        assert samples["integrationhub_catalog_ingestion_records_total"].labels == {
            "partner_type": "alpha",
            "outcome": "rejected",
        }
        assert "integrationhub_catalog_sync_retries_total" in samples
        assert samples["integrationhub_catalog_sync_retries_total"].value == 2
        assert "integrationhub_catalog_rejected_records_total" in samples
        assert "integrationhub_catalog_unmapped_categories_total" in samples
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)



@pytest.mark.parametrize(
    ("scenario", "expected_status", "expected_successes", "expected_deliveries"),
    [
        ("partial", "completed_with_errors", 1, 1),
        ("rejected", "completed_with_errors", 0, 0),
        ("empty", "completed", 0, 0),
    ],
)
def test_completion_outbox_requires_at_least_one_successful_record(
    scenario, expected_status, expected_successes, expected_deliveries
):
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        webhook = Webhook(
            integration_id=integration.id,
            target_url="https://subscriber.example.test",
            event_type="catalog.sync.completed",
            signing_secret="test-encrypted-placeholder",
            is_active=True,
        )
        db.add(webhook)
        db.flush()

        rejected = canonical_record(
            0,
            None,
            errors=[
                CanonicalAdapterError(
                    code="invalid_price",
                    message="Invalid partner price.",
                    field="price_amount",
                )
            ],
        )
        valid = canonical_record(1, canonical_product("valid-item"))
        records = (
            [rejected, valid]
            if scenario == "partial"
            else [rejected]
            if scenario == "rejected"
            else []
        )
        service = make_service(db, StubAdapter([make_snapshot(records)]))
        configure(db, service, integration, merchant, store)
        run, _ = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"outbox-eligibility-{scenario}-{uuid.uuid4()}",
        )

        deliveries = db.scalars(
            select(WebhookDelivery).where(WebhookDelivery.webhook_id == webhook.id)
        ).all()
        assert run.status == expected_status
        assert run.successful_record_count == expected_successes
        assert len(deliveries) == expected_deliveries
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


@pytest.mark.parametrize("idempotency_key", ["", "   ", "\t \n", "x" * 256])
def test_idempotency_key_rejects_empty_whitespace_only_and_overlong_values(idempotency_key):
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, _merchant, _store = create_owner_context(db)
        owner_id = owner.id
        service = make_service(db, StubAdapter([]))
        from app.exceptions.custom_exceptions import ValidationAppError

        with pytest.raises(ValidationAppError):
            service.sync(
                integration_id=integration.id,
                owner_id=owner.id,
                idempotency_key=idempotency_key,
            )
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_nonempty_idempotency_key_is_preserved_exactly():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        service = make_service(db, StubAdapter([]))
        configure(db, service, integration, merchant, store)
        key = "  caller supplied key  "
        run, reused = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=key,
        )
        assert reused is False
        assert run.request_idempotency_key == key
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_category_change_without_new_name_uses_new_external_identifier_as_fallback():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        initial = canonical_product()
        changed_category = canonical_product(
            updated_at=CATALOG_TIME + timedelta(minutes=1),
            external_category_id="drinks",
            present=["external_category_id", "source_updated_at"],
        )
        adapter = StubAdapter([
            make_snapshot([canonical_record(0, initial)]),
            make_snapshot([canonical_record(0, changed_category)]),
        ])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"category-before-{uuid.uuid4()}",
        )
        run, _ = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"category-after-{uuid.uuid4()}",
        )
        product = db.scalar(
            select(CatalogProduct).where(
                CatalogProduct.integration_id == integration.id,
                CatalogProduct.external_product_id == "item-1",
            )
        )
        categories = {
            category.external_category_id: category
            for category in db.scalars(
                select(CatalogCategory).where(
                    CatalogCategory.integration_id == integration.id
                )
            ).all()
        }
        assert run.status == "completed"
        assert product.category.external_category_id == "drinks"
        assert categories["drinks"].name == "drinks"
        assert categories["wraps"].name == "Wraps"
        assert categories["drinks"].id != categories["wraps"].id
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_connection_cannot_change_store_while_products_reference_previous_store():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        adapter = StubAdapter([make_snapshot([canonical_record(0, canonical_product())])])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"store-current-{uuid.uuid4()}",
        )

        replacement_store = Store(
            merchant_id=merchant.id,
            external_store_id="replacement-store",
            name="Replacement store",
            currency_code="INR",
        )
        db.add(replacement_store)
        db.flush()

        from app.exceptions.custom_exceptions import ConflictError

        with pytest.raises(ConflictError, match="products still reference"):
            service.configure_connection(
                integration_id=integration.id,
                owner_id=owner.id,
                merchant_id=merchant.id,
                store_id=replacement_store.id,
                partner_type="alpha",
                is_enabled=True,
            )
        connection = service.repo.get_connection(integration.id)
        assert connection.store_id == store.id
        assert db.scalar(
            select(func.count()).select_from(CatalogProduct).where(
                CatalogProduct.integration_id == integration.id,
                CatalogProduct.store_id == store.id,
            )
        ) == 1
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_products_absent_from_later_response_are_not_deleted_or_deactivated():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        adapter = StubAdapter([
            make_snapshot([canonical_record(0, canonical_product())]),
            make_snapshot([]),
        ])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)
        first, _ = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"present-snapshot-{uuid.uuid4()}",
        )
        second, _ = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"absent-snapshot-{uuid.uuid4()}",
        )
        stored = db.scalar(
            select(CatalogProduct).where(
                CatalogProduct.integration_id == integration.id,
                CatalogProduct.external_product_id == "item-1",
            )
        )
        assert first.status == second.status == "completed"
        assert stored is not None
        assert stored.availability_status == "in_stock"
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_retry_after_beyond_current_budget_defers_replay_without_retrying_early(monkeypatch):
    from app.core.config import settings
    from app.exceptions.custom_exceptions import ConflictError

    class RateLimitedError(Exception):
        classification = "rate_limited"
        retry_after_seconds = 5.0

    monkeypatch.setattr(settings, "CATALOG_SYNC_MAX_ATTEMPTS", 3)
    monkeypatch.setattr(settings, "CATALOG_SYNC_OVERALL_TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr(settings, "CATALOG_SYNC_RETRY_MAX_DELAY_SECONDS", 0.1)

    owner_id = None
    db = SessionLocal()
    delays = []
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        snapshot = make_snapshot([canonical_record(0, canonical_product())])
        adapter = StubAdapter([snapshot])
        factory = ClientFactory(failures=[RateLimitedError()])
        service = make_service(
            db,
            adapter,
            client_factory=factory,
            sleep=delays.append,
            random_fn=lambda: 0.0,
        )
        configure(db, service, integration, merchant, store)

        run, _ = service.sync(
            integration_id=integration.id,
            owner_id=owner.id,
            idempotency_key=f"defer-retry-after-{uuid.uuid4()}",
        )
        assert run.status == "failed"
        assert run.error_info["error"]["code"] == "partner_retry_deferred"
        assert run.error_info["retry_count"] == 0
        assert run.error_info["retry_deferred"] is True
        assert run.error_info["retry_after_seconds"] == 5.0
        due = datetime.fromisoformat(run.error_info["retry_not_before"])
        assert due > datetime.now(timezone.utc)
        assert factory.calls == 1
        assert delays == []

        with pytest.raises(ConflictError, match="not be replayed before"):
            service.replay(
                integration_id=integration.id,
                owner_id=owner.id,
                run_id=run.id,
            )
        assert db.scalar(
            select(func.count()).select_from(CatalogIngestionRun).where(
                CatalogIngestionRun.integration_id == integration.id
            )
        ) == 1

        # Once the partner's minimum delay has elapsed, a manual replay is allowed.
        service.clock = lambda: due + timedelta(seconds=1)
        replayed, reused = service.replay(
            integration_id=integration.id,
            owner_id=owner.id,
            run_id=run.id,
        )
        assert reused is False
        assert replayed.status == "completed"
        assert replayed.replay_of_run_id == run.id
        assert factory.calls == 2
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)



def test_retry_after_above_backoff_cap_is_respected_before_next_request(monkeypatch):
    from app.core.config import settings

    class RateLimitedError(Exception):
        classification = "rate_limited"
        retry_after_seconds = 4.0

    monkeypatch.setattr(settings, "CATALOG_SYNC_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(settings, "CATALOG_SYNC_RETRY_BASE_DELAY_SECONDS", 0.1)
    monkeypatch.setattr(settings, "CATALOG_SYNC_RETRY_MAX_DELAY_SECONDS", 0.1)

    delays = []
    db = SessionLocal()
    try:
        service = make_service(
            db,
            StubAdapter([]),
            client_factory=ClientFactory(failures=[RateLimitedError()]),
            sleep=delays.append,
            random_fn=lambda: 0.0,
        )
        payload, retry_count = service._fetch_with_retries("alpha")

        assert payload == {"catalog": "fixture"}
        assert retry_count == 1
        assert delays == [4.0]
    finally:
        db.close()

@pytest.mark.parametrize("retry_after", [0.05, 0.1, 0.5])
def test_retry_after_short_equal_and_longer_than_local_cap_is_respected(
    monkeypatch, retry_after: float
):
    from app.core.config import settings

    class RateLimitedError(Exception):
        classification = "rate_limited"

        def __init__(self):
            self.retry_after_seconds = retry_after

    monkeypatch.setattr(settings, "CATALOG_SYNC_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(settings, "CATALOG_SYNC_RETRY_BASE_DELAY_SECONDS", 0.1)
    monkeypatch.setattr(settings, "CATALOG_SYNC_RETRY_MAX_DELAY_SECONDS", 0.1)

    delays = []
    db = SessionLocal()
    try:
        service = make_service(
            db,
            StubAdapter([]),
            client_factory=ClientFactory(failures=[RateLimitedError()]),
            sleep=delays.append,
            random_fn=lambda: 0.0,
        )
        payload, retry_count = service._fetch_with_retries("alpha")
        assert payload == {"catalog": "fixture"}
        assert retry_count == 1
        assert delays == [retry_after]
    finally:
        db.close()


@pytest.mark.parametrize(
    "retry_after",
    [None, "invalid", float("nan"), float("inf"), -1.0],
)
def test_invalid_or_absent_retry_after_uses_bounded_local_backoff(
    monkeypatch, retry_after
):
    from app.core.config import settings

    class TransientError(Exception):
        classification = "transient"

        def __init__(self):
            self.retry_after_seconds = retry_after

    monkeypatch.setattr(settings, "CATALOG_SYNC_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(settings, "CATALOG_SYNC_RETRY_BASE_DELAY_SECONDS", 1.0)
    monkeypatch.setattr(settings, "CATALOG_SYNC_RETRY_MAX_DELAY_SECONDS", 0.25)

    delays = []
    db = SessionLocal()
    try:
        service = make_service(
            db,
            StubAdapter([]),
            client_factory=ClientFactory(failures=[TransientError()]),
            sleep=delays.append,
            random_fn=lambda: 0.5,
        )
        payload, retry_count = service._fetch_with_retries("alpha")
        assert payload == {"catalog": "fixture"}
        assert retry_count == 1
        assert delays == [0.125]
    finally:
        db.close()




def test_loaded_parent_relationship_collections_reflect_child_repopulation_after_clear():
    owner_id = None
    db = SessionLocal()
    try:
        owner, integration, merchant, store = create_owner_context(db)
        owner_id = owner.id
        initial = canonical_product()
        cleared = canonical_product(
            updated_at=CATALOG_TIME + timedelta(minutes=1),
            variants=[],
            modifier_groups=[],
        )
        repopulated = canonical_product(
            updated_at=CATALOG_TIME + timedelta(minutes=2),
        )
        adapter = StubAdapter([
            make_snapshot([canonical_record(0, initial)]),
            make_snapshot([canonical_record(0, cleared)]),
            make_snapshot([canonical_record(0, repopulated)]),
        ])
        service = make_service(db, adapter)
        configure(db, service, integration, merchant, store)

        product = None
        for key in ("children-initial", "children-clear", "children-repopulate"):
            run, reused = service.sync(
                integration_id=integration.id,
                owner_id=owner.id,
                idempotency_key=f"{key}-{uuid.uuid4()}",
            )
            assert reused is False
            assert run.status == "completed"

            if product is None:
                product = db.scalar(
                    select(CatalogProduct).where(
                        CatalogProduct.integration_id == integration.id,
                        CatalogProduct.external_product_id == "item-1",
                    )
                )
                assert product is not None
                # Load all relationships before subsequent updates.
                assert len(product.variants) == 1
                assert len(product.modifier_groups) == 1
                assert len(product.modifier_groups[0].options) == 1
            elif key == "children-clear":
                # The same ORM object must observe an explicit collection clear.
                assert product.variants == []
                assert product.modifier_groups == []
            else:
                # Repopulation must update those already-loaded collections in
                # the same Session, not only create rows visible after refresh.
                assert len(product.variants) == 1
                assert len(product.modifier_groups) == 1
                assert len(product.modifier_groups[0].options) == 1
                assert product.variants[0].external_variant_id == "regular"
                assert product.modifier_groups[0].options[0].external_option_id == "cheese"
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)
