"""End-to-end catalog acceptance using the actual Alpha/Beta adapters and PostgreSQL."""

from __future__ import annotations

import uuid
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import event as sqlalchemy_event, func, select

from app.core.database import SessionLocal
from app.models.catalog import (
    CatalogProduct,
    ModifierGroup,
    ModifierOption,
    ProductVariant,
)
from app.models.catalog_ingestion import CatalogIngestionRecord, CatalogIngestionRun
from app.models.catalog_connection import CatalogConnection
from app.models.merchant import Merchant
from app.models.store import Store
from app.models.user import User
from app.models.webhook import Webhook
from app.models.webhook_delivery import WebhookDelivery
from tests.catalog.integration.support import (
    PartnerReply,
    PartnerReplyQueue,
    _alpha_item,
    _alpha_payload,
    catalog_api_client,
    configure_catalog_connection,
    create_additional_integration,
    create_catalog_context,
    delete_owner,
    load_partner_fixture,
    trigger_catalog_sync,
)


def _seed_children() -> tuple[list[dict], list[dict]]:
    return (
        [
            {
                "variant_id": "regular",
                "variant_name": "Regular",
                "product_price": "49.00",
                "stock_status": "in_stock",
            }
        ],
        [
            {
                "group_id": "extras",
                "group_name": "Extras",
                "required": False,
                "min_selections": 0,
                "max_selections": 1,
                "options": [
                    {
                        "option_id": "cheese",
                        "option_name": "Extra cheese",
                        "price_adjustment": "10.00",
                    }
                ],
            }
        ],
    )


def test_partner_alpha_and_beta_api_sync_persist_full_catalog_and_reuse_idempotency_key(
    monkeypatch,
):
    """Both real adapters run through TestClient, the service and PostgreSQL migrations."""
    fixtures = (
        ("alpha", "alpha_catalog.json", "merchant-alpha-01", "store-alpha-01"),
        ("beta", "beta_catalog.json", "merchant-beta-01", "store-beta-01"),
    )
    for partner_type, filename, external_merchant_id, external_store_id in fixtures:
        owner_id = None
        db = SessionLocal()
        try:
            context = create_catalog_context(
                db,
                external_merchant_id=external_merchant_id,
                external_store_id=external_store_id,
            )
            owner_id = context.owner.id
            replies = PartnerReplyQueue([PartnerReply(payload=load_partner_fixture(filename))])
            with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
                connection = configure_catalog_connection(client, context, partner_type)
                assert connection["external_merchant_id"] == external_merchant_id
                assert connection["external_store_id"] == external_store_id

                first = trigger_catalog_sync(
                    client, context.integration.id, f"{partner_type}-acceptance-sync-1"
                )
                assert first["status"] == "completed"
                assert first["received_record_count"] == 3
                assert first["successful_record_count"] == 3
                assert first["rejected_record_count"] == 0

                products = client.get(
                    f"/api/v1/integrations/{context.integration.id}/catalog/products?limit=1&offset=0"
                )
                assert products.status_code == 200
                assert len(products.json()["items"]) == 1
                assert products.json()["meta"] == {
                    "total": 3, "limit": 1, "offset": 0
                }
                oversized_page = client.get(
                    f"/api/v1/integrations/{context.integration.id}/catalog/products?limit=101"
                )
                assert oversized_page.status_code == 422

                stored_products = db.scalars(
                    select(CatalogProduct).where(
                        CatalogProduct.integration_id == context.integration.id
                    )
                ).all()
                assert len(stored_products) == 3

                variant_count = db.scalar(
                    select(func.count())
                    .select_from(ProductVariant)
                    .join(CatalogProduct)
                    .where(CatalogProduct.integration_id == context.integration.id)
                )
                modifier_count = db.scalar(
                    select(func.count())
                    .select_from(ModifierGroup)
                    .join(CatalogProduct)
                    .where(CatalogProduct.integration_id == context.integration.id)
                )
                option_count = db.scalar(
                    select(func.count())
                    .select_from(ModifierOption)
                    .join(ModifierGroup)
                    .join(CatalogProduct)
                    .where(CatalogProduct.integration_id == context.integration.id)
                )
                assert variant_count >= 2
                assert modifier_count >= 1
                assert option_count >= 2

                detail = client.get(
                    f"/api/v1/integrations/{context.integration.id}/catalog/ingestions/{first['id']}"
                )
                assert detail.status_code == 200
                assert len(detail.json()["records"]) == 3

                repeated = trigger_catalog_sync(
                    client, context.integration.id, f"{partner_type}-acceptance-sync-1"
                )
                assert repeated["id"] == first["id"]
                assert repeated["reused"] is True
                assert len(replies.requests) == 1
                assert db.scalar(
                    select(func.count()).select_from(CatalogProduct).where(
                        CatalogProduct.integration_id == context.integration.id
                    )
                ) == 3

                history = client.get(
                    f"/api/v1/integrations/{context.integration.id}/catalog/ingestions"
                )
                assert history.status_code == 200
                assert history.json()["meta"]["total"] == 1
        finally:
            db.rollback()
            db.close()
            delete_owner(owner_id)


def test_equivalent_alpha_and_beta_envelopes_create_equivalent_canonical_entities(monkeypatch):
    owner_id = None
    db = SessionLocal()
    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-test",
            external_store_id="store-test",
        )
        owner_id = context.owner.id
        beta_integration = create_additional_integration(
            db, context.owner, "Beta equivalent"
        )
        beta_merchant = Merchant(
            owner_id=context.owner.id,
            external_merchant_id="merchant-beta-equivalent",
            name="Beta equivalent merchant",
        )
        db.add(beta_merchant)
        db.flush()
        beta_store = Store(
            merchant_id=beta_merchant.id,
            external_store_id="store-beta-equivalent",
            name="Beta equivalent store",
            currency_code="INR",
        )
        db.add(beta_store)
        db.commit()
        beta_context = type(context)(
            owner=context.owner,
            integration=beta_integration,
            merchant=beta_merchant,
            store=beta_store,
        )
        beta_payload = load_partner_fixture("beta_equivalent.json")
        beta_payload["merchant"]["id"] = beta_merchant.external_merchant_id
        beta_payload["location"]["id"] = beta_store.external_store_id
        replies = PartnerReplyQueue(
            [
                PartnerReply(payload=load_partner_fixture("alpha_equivalent.json")),
                PartnerReply(payload=beta_payload),
            ]
        )
        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, "alpha")
            configure_catalog_connection(client, beta_context, "beta")
            alpha_run = trigger_catalog_sync(client, context.integration.id, "alpha-equivalent")
            beta_run = trigger_catalog_sync(client, beta_context.integration.id, "beta-equivalent")
            assert alpha_run["status"] == beta_run["status"] == "completed"

            alpha = db.scalar(
                select(CatalogProduct).where(
                    CatalogProduct.integration_id == context.integration.id
                )
            )
            beta = db.scalar(
                select(CatalogProduct).where(
                    CatalogProduct.integration_id == beta_context.integration.id
                )
            )
            assert alpha.name == beta.name == "Paneer Wrap"
            assert alpha.description == beta.description == "Fresh paneer wrap"
            assert alpha.price_amount == beta.price_amount == Decimal("199.00")
            assert alpha.currency_code == beta.currency_code == "INR"
            assert alpha.availability_status == beta.availability_status == "in_stock"

            alpha_variant = db.scalar(
                select(ProductVariant).where(ProductVariant.product_id == alpha.id)
            )
            beta_variant = db.scalar(
                select(ProductVariant).where(ProductVariant.product_id == beta.id)
            )
            assert alpha_variant.name == beta_variant.name == "Regular"
            assert alpha_variant.price_override == beta_variant.price_override == Decimal("199.00")

            alpha_group = db.scalar(
                select(ModifierGroup).where(ModifierGroup.product_id == alpha.id)
            )
            beta_group = db.scalar(
                select(ModifierGroup).where(ModifierGroup.product_id == beta.id)
            )
            assert alpha_group.name == beta_group.name == "Extras"
            alpha_option = db.scalar(
                select(ModifierOption).where(ModifierOption.modifier_group_id == alpha_group.id)
            )
            beta_option = db.scalar(
                select(ModifierOption).where(ModifierOption.modifier_group_id == beta_group.id)
            )
            assert alpha_option.name == beta_option.name == "Extra cheese"
            assert alpha_option.price_adjustment == beta_option.price_adjustment == Decimal("20.00")
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_partial_updates_explicit_null_empty_collections_malformed_records_and_stale_snapshot(
    monkeypatch,
):
    owner_id = None
    db = SessionLocal()
    try:
        merchant_id = "merchant-dq"
        store_id = "store-dq"
        context = create_catalog_context(
            db,
            external_merchant_id=merchant_id,
            external_store_id=store_id,
        )
        owner_id = context.owner.id
        variants, groups = _seed_children()
        initial = _alpha_payload(
            merchant_id,
            store_id,
            [
                _alpha_item(
                    "item-1",
                    "Before",
                    variants=variants,
                    modifier_groups=groups,
                )
            ],
        )
        newer_partial = _alpha_payload(
            merchant_id,
            store_id,
            [
                _alpha_item(
                    "item-1",
                    "After",
                    updated_at="2026-12-11T10:05:00Z",
                    include_description=False,
                )
            ],
            "2026-12-11T10:05:00Z",
        )
        explicit_clear = _alpha_payload(
            merchant_id,
            store_id,
            [
                {
                    "product_id": "item-1",
                    "description": None,
                    "variants": [],
                    "modifier_groups": [],
                    "updated_at": "2026-12-11T10:06:00Z",
                }
            ],
            "2026-12-11T10:06:00Z",
        )
        mixed_quality = _alpha_payload(
            merchant_id,
            store_id,
            [
                _alpha_item(
                    "bad-item",
                    "Malformed price",
                    price="NaN",
                    updated_at="2026-12-11T10:07:00Z",
                ),
                _alpha_item(
                    "good-item",
                    "Good item",
                    price="25.00",
                    updated_at="2026-12-11T10:07:00Z",
                ),
            ],
            "2026-12-11T10:07:00Z",
        )
        stale = _alpha_payload(
            merchant_id,
            store_id,
            [
                _alpha_item(
                    "item-1",
                    "Older value must not win",
                    price="1.00",
                    updated_at="2026-12-11T10:04:00Z",
                )
            ],
            "2026-12-11T10:04:00Z",
        )
        replies = PartnerReplyQueue(
            [PartnerReply(payload=value) for value in (
                initial, newer_partial, explicit_clear, mixed_quality, stale
            )]
        )
        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, "alpha")

            first = trigger_catalog_sync(client, context.integration.id, "dq-initial")
            assert first["status"] == "completed"
            stored = db.scalar(
                select(CatalogProduct).where(
                    CatalogProduct.integration_id == context.integration.id,
                    CatalogProduct.external_product_id == "item-1",
                )
            )
            assert stored.name == "Before"
            assert stored.description == "Original description"
            assert len(stored.variants) == 1
            assert len(stored.modifier_groups) == 1

            second = trigger_catalog_sync(client, context.integration.id, "dq-partial")
            assert second["status"] == "completed"
            db.refresh(stored)
            assert stored.name == "After"
            assert stored.description == "Original description"
            assert stored.price_amount == Decimal("49.00")
            assert len(stored.variants) == 1
            assert len(stored.modifier_groups) == 1

            third = trigger_catalog_sync(client, context.integration.id, "dq-clear")
            assert third["status"] == "completed"
            db.refresh(stored)
            assert stored.name == "After"
            assert stored.description is None
            assert stored.price_amount == Decimal("49.00")
            assert len(stored.variants) == 0
            assert len(stored.modifier_groups) == 0

            fourth = trigger_catalog_sync(client, context.integration.id, "dq-malformed")
            assert fourth["status"] == "completed_with_errors"
            assert fourth["successful_record_count"] == 1
            assert fourth["rejected_record_count"] == 1
            assert db.scalar(
                select(func.count()).select_from(CatalogProduct).where(
                    CatalogProduct.integration_id == context.integration.id,
                    CatalogProduct.external_product_id == "bad-item",
                )
            ) == 0
            assert db.scalar(
                select(func.count()).select_from(CatalogProduct).where(
                    CatalogProduct.integration_id == context.integration.id,
                    CatalogProduct.external_product_id == "good-item",
                )
            ) == 1

            quarantine = client.get(
                f"/api/v1/integrations/{context.integration.id}/catalog/quarantine"
            )
            assert quarantine.status_code == 200
            assert quarantine.json()["meta"]["total"] == 1
            item = quarantine.json()["items"][0]
            assert item["external_product_id"] == "bad-item"
            assert "invalid_price" in item["error_codes"]
            assert "raw_record" not in item

            fifth = trigger_catalog_sync(client, context.integration.id, "dq-stale")
            assert fifth["status"] == "completed"
            assert fifth["skipped_record_count"] == 1
            db.refresh(stored)
            assert stored.name == "After"
            assert stored.price_amount == Decimal("49.00")
            assert stored.description is None

            history = client.get(
                f"/api/v1/integrations/{context.integration.id}/catalog/ingestions"
            )
            assert history.status_code == 200
            assert history.json()["meta"]["total"] == 5
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


@pytest.mark.parametrize(
    ("first_reply", "expected_retry_count", "expected_status", "expected_error"),
    [
        ("timeout", 1, "completed", None),
        (
            PartnerReply(
                status_code=429,
                payload={"error": "rate limited"},
                headers={"Retry-After": "0.4"},
            ),
            1,
            "completed",
            None,
        ),
        (PartnerReply(status_code=503, payload={"error": "temporarily unavailable"}), 1, "completed", None),
        (PartnerReply(status_code=401, payload={"error": "credentials rejected"}), 0, "failed", "partner_authentication_failure"),
    ],
)
def test_partner_timeout_429_503_and_authentication_failure_classification(
    monkeypatch,
    first_reply,
    expected_retry_count,
    expected_status,
    expected_error,
):
    owner_id = None
    db = SessionLocal()
    delays: list[float] = []
    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-retry",
            external_store_id="store-retry",
        )
        owner_id = context.owner.id
        payload = _alpha_payload(
            "merchant-retry",
            "store-retry",
            [_alpha_item("retry-item", "Retry recovered", price="15.00")],
        )
        replies = PartnerReplyQueue([first_reply, PartnerReply(payload=payload)])
        with catalog_api_client(
            monkeypatch, db, context.owner, replies, retry_delays=delays
        ) as client:
            configure_catalog_connection(client, context, "alpha")
            run = trigger_catalog_sync(
                client, context.integration.id, f"retry-classification-{uuid.uuid4()}"
            )
            assert run["status"] == expected_status
            assert run["error_info"]["retry_count"] == expected_retry_count
            assert len(replies.requests) == expected_retry_count + 1
            if expected_error is not None:
                assert run["error_info"]["error"]["code"] == expected_error
                assert db.scalar(
                    select(func.count()).select_from(CatalogProduct).where(
                        CatalogProduct.integration_id == context.integration.id
                    )
                ) == 0
            else:
                assert run["successful_record_count"] == 1
                assert len(delays) == 1
                if isinstance(first_reply, PartnerReply) and first_reply.status_code == 429:
                    assert delays[0] >= 0.4
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_retry_exhaustion_then_replay_recovers_once_without_duplicate_products(monkeypatch):
    owner_id = None
    db = SessionLocal()
    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-replay",
            external_store_id="store-replay",
        )
        owner_id = context.owner.id
        payload = _alpha_payload(
            "merchant-replay",
            "store-replay",
            [_alpha_item("replay-item", "Recovered after retry exhaustion", price="29.00")],
        )
        replies = PartnerReplyQueue(
            [
                PartnerReply(status_code=503, payload={"error": "down"}),
                PartnerReply(status_code=503, payload={"error": "down"}),
                PartnerReply(status_code=503, payload={"error": "down"}),
                PartnerReply(payload=payload),
            ]
        )
        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, "alpha")
            failed = trigger_catalog_sync(
                client, context.integration.id, "retry-exhaustion-original"
            )
            assert failed["status"] == "failed"
            assert failed["error_info"]["retry_count"] == 2
            assert failed["error_info"]["error"]["code"] == "partner_transient_failure"
            assert len(replies.requests) == 3
            assert db.scalar(
                select(func.count()).select_from(CatalogProduct).where(
                    CatalogProduct.integration_id == context.integration.id
                )
            ) == 0

            replay = client.post(
                f"/api/v1/integrations/{context.integration.id}/catalog/ingestions/{failed['id']}/replay"
            )
            assert replay.status_code == 200, replay.text
            replay_run = replay.json()
            assert replay_run["status"] == "completed"
            assert replay_run["replay_of_run_id"] == failed["id"]
            assert len(replies.requests) == 4

            replay_again = client.post(
                f"/api/v1/integrations/{context.integration.id}/catalog/ingestions/{failed['id']}/replay"
            )
            assert replay_again.status_code == 200
            assert replay_again.json()["id"] == replay_run["id"]
            assert replay_again.json()["reused"] is True

            assert db.scalar(
                select(func.count()).select_from(CatalogProduct).where(
                    CatalogProduct.integration_id == context.integration.id,
                    CatalogProduct.external_product_id == "replay-item",
                )
            ) == 1
            assert db.scalar(
                select(func.count()).select_from(CatalogIngestionRun).where(
                    CatalogIngestionRun.integration_id == context.integration.id
                )
            ) == 2
            history = client.get(
                f"/api/v1/integrations/{context.integration.id}/catalog/ingestions"
            )
            assert history.status_code == 200
            assert history.json()["meta"]["total"] == 2
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


@pytest.mark.parametrize(
    ("identity_field", "bad_value", "expected_code"),
    [
        ("merchant_id", "unexpected-merchant", "merchant_identity_mismatch"),
        ("store_id", "unexpected-store", "store_identity_mismatch"),
    ],
)
def test_unexpected_partner_merchant_or_store_identity_is_rejected_before_any_catalog_write(
    monkeypatch,
    identity_field,
    bad_value,
    expected_code,
):
    owner_id = None
    db = SessionLocal()
    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-identity",
            external_store_id="store-identity",
        )
        owner_id = context.owner.id
        payload = _alpha_payload(
            "merchant-identity",
            "store-identity",
            [_alpha_item("must-not-write", "Must not write")],
        )
        payload[identity_field] = bad_value
        replies = PartnerReplyQueue([PartnerReply(payload=payload)])
        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, "alpha")
            run = trigger_catalog_sync(
                client, context.integration.id, f"identity-mismatch-{identity_field}"
            )
            assert run["status"] == "failed"
            assert run["error_info"]["error"]["code"] == expected_code
            assert db.scalar(
                select(func.count()).select_from(CatalogProduct).where(
                    CatalogProduct.integration_id == context.integration.id
                )
            ) == 0
            detail = client.get(
                f"/api/v1/integrations/{context.integration.id}/catalog/ingestions/{run['id']}"
            )
            assert detail.status_code == 200
            assert detail.json()["successful_record_count"] == 0
            assert detail.json()["rejected_record_count"] == 1
            records = detail.json()["records"]
            assert len(records) == 1
            assert records[0]["outcome_status"] == "rejected"
            assert records[0]["validation_errors"][0]["code"] == expected_code
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_catalog_products_and_completion_outbox_roll_back_together_on_commit_failure(
    monkeypatch,
):
    owner_id = None
    db = SessionLocal()
    injected = False

    def fail_catalog_commit(session):
        nonlocal injected
        if injected or session.in_nested_transaction():
            return
        candidates = list(session.identity_map.values()) + list(session.new) + list(session.dirty)
        if any(
            isinstance(item, CatalogIngestionRun)
            and item.status in {"completed", "completed_with_errors"}
            for item in candidates
        ):
            injected = True
            raise RuntimeError("controlled final catalog transaction failure")

    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-atomic",
            external_store_id="store-atomic",
        )
        owner_id = context.owner.id
        webhook = Webhook(
            integration_id=context.integration.id,
            target_url="https://receiver.example.test/catalog",
            event_type="catalog.sync.completed",
            signing_secret="test-encrypted-placeholder",
            is_active=True,
        )
        db.add(webhook)
        db.commit()

        payload = _alpha_payload(
            "merchant-atomic",
            "store-atomic",
            [_alpha_item("atomic-item", "Atomic item", price="19.00")],
        )
        replies = PartnerReplyQueue([PartnerReply(payload=payload)])
        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, "alpha")
            sqlalchemy_event.listen(db, "before_commit", fail_catalog_commit)
            run = trigger_catalog_sync(
                client, context.integration.id, "atomic-catalog-rollback"
            )
            assert run["status"] == "failed"

            assert run["failed_record_count"] == 1
            assert db.scalar(
                select(func.count()).select_from(CatalogProduct).where(
                    CatalogProduct.integration_id == context.integration.id
                )
            ) == 0
            assert db.scalar(
                select(func.count()).select_from(WebhookDelivery).where(
                    WebhookDelivery.webhook_id == webhook.id
                )
            ) == 0

            # The response and committed database state must agree after the
            # failed catalog/outbox transaction has been rolled back.
            fresh = SessionLocal()
            try:
                persisted = fresh.get(CatalogIngestionRun, uuid.UUID(run["id"]))
                assert persisted is not None
                failed_audits = fresh.scalars(
                    select(CatalogIngestionRecord).where(
                        CatalogIngestionRecord.run_id == persisted.id,
                        CatalogIngestionRecord.outcome_status == "failed",
                    )
                ).all()
                product_count = fresh.scalar(
                    select(func.count()).select_from(CatalogProduct).where(
                        CatalogProduct.integration_id == context.integration.id
                    )
                )
                delivery_count = fresh.scalar(
                    select(func.count()).select_from(WebhookDelivery).where(
                        WebhookDelivery.webhook_id == webhook.id
                    )
                )
                assert persisted.status == "failed"
                assert persisted.successful_record_count == 0
                assert persisted.failed_record_count == len(failed_audits) == 1
                assert persisted.failed_record_count == run["failed_record_count"]
                assert product_count == 0
                assert delivery_count == 0
            finally:
                fresh.close()
    finally:
        try:
            sqlalchemy_event.remove(db, "before_commit", fail_catalog_commit)
        except Exception:
            pass
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_health_endpoint_returns_null_last_run_when_catalog_has_not_synced(monkeypatch):
    """Regression: a new configured connection has no run rows yet."""
    owner_id = None
    db = SessionLocal()
    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-health",
            external_store_id="store-health",
        )
        owner_id = context.owner.id
        replies = PartnerReplyQueue([])
        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, "alpha")
            response = client.get(
                f"/api/v1/integrations/{context.integration.id}/catalog/health"
            )
            assert response.status_code == 200, response.text
            assert response.json()["configured"] is True
            assert response.json()["last_run_status"] is None
            assert response.json()["products_count"] == 0
            assert response.json()["runs_last_24_hours"] == 0
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def _nested_partner_fixture(
    partner_type: str,
    *,
    timestamp: str,
    collection: str,
    invalid_collection: object = None,
) -> tuple[dict, str, str, str]:
    """Return a real partner envelope with one product and requested nested collection state."""
    fixture = deepcopy(
        load_partner_fixture(
            "alpha_catalog.json" if partner_type == "alpha" else "beta_catalog.json"
        )
    )
    if partner_type == "alpha":
        merchant_id = fixture["merchant_id"]
        store_id = fixture["store_id"]
        fixture["catalog_updated_at"] = timestamp
        fixture["items"] = fixture["items"][:1]
        product = fixture["items"][0]
        product["updated_at"] = timestamp
        group = product["modifier_groups"][0]
        collection_key = "options"
        product_id = product["product_id"]
    else:
        merchant_id = fixture["merchant"]["id"]
        store_id = fixture["location"]["id"]
        fixture["catalog"]["updated_at"] = timestamp
        fixture["catalog"]["products"] = fixture["catalog"]["products"][:1]
        product = fixture["catalog"]["products"][0]
        product["updated"] = timestamp
        group = product["modifier_sets"][0]
        collection_key = "choices"
        product_id = product["item"]["sku"]

    if collection == "omit":
        group.pop(collection_key, None)
    elif collection == "empty":
        group[collection_key] = []
    elif collection == "populated":
        if partner_type == "alpha":
            group[collection_key] = [
                {
                    "option_id": "alpha-extra-bacon",
                    "option_name": "Extra bacon",
                    "price_adjustment": "35.00",
                    "stock_status": "in_stock",
                }
            ]
        else:
            group[collection_key] = [
                {
                    "option": {"code": "BETA-EXTRA-CHILLI", "label": "Extra chilli"},
                    "surcharge": {"value": "5.00", "currency": "INR"},
                    "availability": {"state": "available"},
                }
            ]
    elif collection == "invalid":
        group[collection_key] = invalid_collection
    elif collection != "source":
        raise ValueError(f"Unsupported nested option state: {collection}")
    return fixture, merchant_id, store_id, product_id


def _stored_modifier_option_ids(db, integration_id):
    product = db.scalar(
        select(CatalogProduct).where(
            CatalogProduct.integration_id == integration_id
        )
    )
    assert product is not None
    groups = list(product.modifier_groups)
    assert len(groups) == 1
    return sorted(option.external_option_id for option in groups[0].options)


@pytest.mark.parametrize("partner_type", ["alpha", "beta"], ids=["alpha", "beta"])
@pytest.mark.parametrize(
    ("invalid_collection", "invalid_name"),
    [
        (None, "explicit-null"),
        ("not-an-array", "wrong-type"),
        (["not-an-option-object"], "malformed-entry"),
    ],
)
def test_nested_modifier_options_omission_empty_populated_and_invalid_states_are_preserved(
    monkeypatch,
    partner_type,
    invalid_collection,
    invalid_name,
):
    """Exercise partner source keys through adapter, API, service and PostgreSQL."""
    owner_id = None
    db = SessionLocal()
    try:
        source_initial, merchant_id, store_id, _ = _nested_partner_fixture(
            partner_type, timestamp="2026-12-11T10:00:00Z", collection="source"
        )
        source_omitted, _, _, _ = _nested_partner_fixture(
            partner_type, timestamp="2026-12-11T10:05:00Z", collection="omit"
        )
        source_empty, _, _, _ = _nested_partner_fixture(
            partner_type, timestamp="2026-12-11T10:06:00Z", collection="empty"
        )
        source_populated, _, _, _ = _nested_partner_fixture(
            partner_type, timestamp="2026-12-11T10:07:00Z", collection="populated"
        )
        source_invalid, _, _, _ = _nested_partner_fixture(
            partner_type,
            timestamp="2026-12-11T10:08:00Z",
            collection="invalid",
            invalid_collection=invalid_collection,
        )
        context = create_catalog_context(
            db,
            external_merchant_id=merchant_id,
            external_store_id=store_id,
        )
        owner_id = context.owner.id
        replies = PartnerReplyQueue(
            [
                PartnerReply(payload=source_initial),
                PartnerReply(payload=source_omitted),
                PartnerReply(payload=source_empty),
                PartnerReply(payload=source_populated),
                PartnerReply(payload=source_invalid),
            ]
        )
        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, partner_type)

            initial = trigger_catalog_sync(
                client, context.integration.id, f"{partner_type}-options-initial"
            )
            assert initial["status"] == "completed"
            initial_ids = _stored_modifier_option_ids(db, context.integration.id)
            assert len(initial_ids) == 2

            omitted = trigger_catalog_sync(
                client, context.integration.id, f"{partner_type}-options-omitted"
            )
            assert omitted["status"] == "completed"
            assert _stored_modifier_option_ids(db, context.integration.id) == initial_ids

            empty = trigger_catalog_sync(
                client, context.integration.id, f"{partner_type}-options-empty"
            )
            assert empty["status"] == "completed"
            assert _stored_modifier_option_ids(db, context.integration.id) == []

            populated = trigger_catalog_sync(
                client, context.integration.id, f"{partner_type}-options-populated"
            )
            assert populated["status"] == "completed"
            expected_option = (
                "alpha-extra-bacon" if partner_type == "alpha" else "BETA-EXTRA-CHILLI"
            )
            assert _stored_modifier_option_ids(db, context.integration.id) == [expected_option]

            invalid = trigger_catalog_sync(
                client,
                context.integration.id,
                f"{partner_type}-options-{invalid_name}",
            )
            assert invalid["status"] == "completed_with_errors"
            assert invalid["rejected_record_count"] == 1
            assert _stored_modifier_option_ids(db, context.integration.id) == [expected_option]

            audit = client.get(
                f"/api/v1/integrations/{context.integration.id}/catalog/ingestions/{invalid['id']}"
            )
            assert audit.status_code == 200
            assert audit.json()["records"][0]["outcome_status"] == "rejected"
            assert not replies.replies
            assert len(replies.requests) == 5
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


@pytest.mark.parametrize(
    ("scenario", "expected_status", "expected_successes", "expected_rejections", "expected_events"),
    [
        ("success", "completed", 1, 0, 1),
        ("partial", "completed_with_errors", 1, 1, 1),
        ("all-rejected", "completed_with_errors", 0, 1, 0),
        ("empty", "completed", 0, 0, 0),
    ],
)
def test_completion_outbox_event_is_eligible_only_when_at_least_one_record_succeeded(
    monkeypatch,
    scenario,
    expected_status,
    expected_successes,
    expected_rejections,
    expected_events,
):
    owner_id = None
    db = SessionLocal()
    try:
        context = create_catalog_context(
            db,
            external_merchant_id=f"merchant-outbox-{scenario}",
            external_store_id=f"store-outbox-{scenario}",
        )
        owner_id = context.owner.id
        webhook = Webhook(
            integration_id=context.integration.id,
            target_url="https://receiver.example.test/catalog",
            event_type="catalog.sync.completed",
            signing_secret="test-encrypted-placeholder",
            is_active=True,
        )
        db.add(webhook)
        db.commit()

        good = _alpha_item(
            f"outbox-good-{scenario}", "Outbox good", price="15.00",
            updated_at="2026-12-11T10:00:00Z",
        )
        bad = _alpha_item(
            f"outbox-bad-{scenario}", "Outbox bad", price="NaN",
            updated_at="2026-12-11T10:00:00Z",
        )
        items = {
            "success": [good],
            "partial": [good, bad],
            "all-rejected": [bad],
            "empty": [],
        }[scenario]
        payload = _alpha_payload(
            f"merchant-outbox-{scenario}",
            f"store-outbox-{scenario}",
            items,
        )
        replies = PartnerReplyQueue([PartnerReply(payload=payload)])
        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, "alpha")
            run = trigger_catalog_sync(
                client, context.integration.id, f"outbox-eligibility-{scenario}"
            )
            assert run["status"] == expected_status
            assert run["successful_record_count"] == expected_successes
            assert run["rejected_record_count"] == expected_rejections

            deliveries = db.scalars(
                select(WebhookDelivery).where(WebhookDelivery.webhook_id == webhook.id)
            ).all()
            assert len(deliveries) == expected_events
            if expected_events:
                assert deliveries[0].event_type == "catalog.sync.completed"
                assert deliveries[0].payload["run_id"] == run["id"]
                assert deliveries[0].payload["successful_record_count"] == expected_successes
                assert "products" not in deliveries[0].payload
                assert "raw_catalog_snapshot" not in deliveries[0].payload
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_partner_retry_after_longer_than_configured_maximum_is_deferred(
    monkeypatch,
):
    owner_id = None
    db = SessionLocal()
    delays: list[float] = []
    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-retry-after-cap",
            external_store_id="store-retry-after-cap",
        )
        owner_id = context.owner.id
        payload = _alpha_payload(
            "merchant-retry-after-cap",
            "store-retry-after-cap",
            [_alpha_item("retry-after-cap", "Retry after cap", price="22.00")],
        )
        replies = PartnerReplyQueue(
            [
                PartnerReply(
                    status_code=429,
                    payload={"error": "slow down"},
                    headers={"Retry-After": "90"},
                ),
                PartnerReply(payload=payload),
            ]
        )
        with catalog_api_client(
            monkeypatch, db, context.owner, replies, retry_delays=delays
        ) as client:
            configure_catalog_connection(client, context, "alpha")
            run = trigger_catalog_sync(
                client, context.integration.id, "retry-after-cap-key"
            )
            assert run["status"] == "failed"
            assert run["error_info"]["error"]["code"] == "partner_retry_deferred"
            assert run["error_info"]["retry_count"] == 0
            assert run["error_info"]["retry_deferred"] is True
            assert run["error_info"]["retry_after_seconds"] == 90.0
            retry_not_before = datetime.fromisoformat(
                run["error_info"]["retry_not_before"]
            )
            assert retry_not_before > datetime.now(timezone.utc)
            assert delays == []
            assert len(replies.requests) == 1
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_manual_replay_cannot_bypass_partner_retry_after_still_in_force(monkeypatch):
    """A 429 Retry-After is a shared partner restriction, not only a sleep hint."""
    owner_id = None
    db = SessionLocal()
    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-replay-retry-after",
            external_store_id="store-replay-retry-after",
        )
        owner_id = context.owner.id
        replies = PartnerReplyQueue(
            [
                PartnerReply(
                    status_code=429,
                    payload={"error": "rate limited"},
                    headers={"Retry-After": "0.05"},
                ),
                PartnerReply(
                    status_code=429,
                    payload={"error": "still rate limited"},
                    headers={"Retry-After": "0.05"},
                ),
                PartnerReply(
                    status_code=429,
                    payload={"error": "partner requested a longer pause"},
                    headers={"Retry-After": "90"},
                ),
                PartnerReply(
                    payload=_alpha_payload(
                        "merchant-replay-retry-after",
                        "store-replay-retry-after",
                        [_alpha_item("must-not-fetch-yet", "Too early", price="10.00")],
                    )
                ),
            ]
        )
        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, "alpha")
            failed = trigger_catalog_sync(
                client, context.integration.id, "retry-after-original"
            )
            assert failed["status"] == "failed"
            assert failed["error_info"]["error"]["code"] == "partner_retry_deferred"
            assert failed["error_info"]["retry_count"] == 2
            assert failed["error_info"]["retry_deferred"] is True
            assert failed["error_info"]["retry_after_seconds"] == 90.0
            assert len(replies.requests) == 3

            replay = client.post(
                f"/api/v1/integrations/{context.integration.id}/catalog/ingestions/{failed['id']}/replay"
            )
            # The original run persists a partner not-before timestamp. A
            # manual replay before that instant is rejected as a conflict.
            assert replay.status_code == 409, replay.text
            assert len(replies.requests) == 3
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_replay_route_has_an_independent_rate_limit(monkeypatch):
    owner_id = None
    db = SessionLocal()
    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-replay-rate-limit",
            external_store_id="store-replay-rate-limit",
        )
        owner_id = context.owner.id
        replies = PartnerReplyQueue(
            [
                PartnerReply(status_code=401, payload={"error": "bad credentials"}),
                PartnerReply(
                    payload=_alpha_payload(
                        "merchant-replay-rate-limit",
                        "store-replay-rate-limit",
                        [_alpha_item("replay-rate-limit", "Too soon", price="12.00")],
                    )
                ),
            ]
        )
        with catalog_api_client(
            monkeypatch,
            db,
            context.owner,
            replies,
            rate_limit_results=[(1, 60), (10000, 60)],
        ) as client:
            configure_catalog_connection(client, context, "alpha")
            failed = trigger_catalog_sync(
                client, context.integration.id, "replay-rate-limit-original"
            )
            assert failed["status"] == "failed"
            replay = client.post(
                f"/api/v1/integrations/{context.integration.id}/catalog/ingestions/{failed['id']}/replay"
            )
            assert replay.status_code == 429, replay.text
            assert len(replies.requests) == 1
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_original_run_and_audit_records_remain_immutable_after_snapshot_replay(monkeypatch):
    owner_id = None
    db = SessionLocal()
    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-immutable-replay",
            external_store_id="store-immutable-replay",
        )
        owner_id = context.owner.id
        payload = _alpha_payload(
            "merchant-immutable-replay",
            "store-immutable-replay",
            [_alpha_item("immutable-product", "Immutable original", price="17.00")],
        )
        replies = PartnerReplyQueue([PartnerReply(payload=payload)])
        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, "alpha")
            original = trigger_catalog_sync(
                client, context.integration.id, "immutable-original"
            )
            assert original["status"] == "completed"
            original_rows = db.scalars(
                select(CatalogIngestionRecord).where(
                    CatalogIngestionRecord.run_id == uuid.UUID(original["id"])
                )
            ).all()
            original_projection = [
                (
                    row.record_index,
                    row.external_product_id,
                    row.outcome_status,
                    row.validation_errors,
                    row.raw_record,
                )
                for row in original_rows
            ]
            original_run_projection = (
                original["status"],
                original["payload_hash"],
                original["received_record_count"],
                original["successful_record_count"],
                original["rejected_record_count"],
                original["skipped_record_count"],
                original["failed_record_count"],
            )

            replay = client.post(
                f"/api/v1/integrations/{context.integration.id}/catalog/ingestions/{original['id']}/replay"
            )
            assert replay.status_code == 200, replay.text
            assert replay.json()["status"] == "completed"
            assert replay.json()["replay_of_run_id"] == original["id"]
            assert len(replies.requests) == 1

            fresh = SessionLocal()
            try:
                persisted_original = fresh.get(
                    CatalogIngestionRun, uuid.UUID(original["id"])
                )
                persisted_rows = fresh.scalars(
                    select(CatalogIngestionRecord).where(
                        CatalogIngestionRecord.run_id == uuid.UUID(original["id"])
                    )
                ).all()
                assert (
                    persisted_original.status,
                    persisted_original.payload_hash,
                    persisted_original.received_record_count,
                    persisted_original.successful_record_count,
                    persisted_original.rejected_record_count,
                    persisted_original.skipped_record_count,
                    persisted_original.failed_record_count,
                ) == original_run_projection
                assert [
                    (
                        row.record_index,
                        row.external_product_id,
                        row.outcome_status,
                        row.validation_errors,
                        row.raw_record,
                    )
                    for row in persisted_rows
                ] == original_projection
            finally:
                fresh.close()
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_whitespace_only_idempotency_key_is_rejected_without_reserving_a_run(monkeypatch):
    owner_id = None
    db = SessionLocal()
    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-whitespace-key",
            external_store_id="store-whitespace-key",
        )
        owner_id = context.owner.id
        replies = PartnerReplyQueue(
            [
                PartnerReply(
                    payload=_alpha_payload(
                        "merchant-whitespace-key",
                        "store-whitespace-key",
                        [_alpha_item("must-not-run", "No sync", price="10.00")],
                    )
                )
            ]
        )
        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, "alpha")
            response = client.post(
                f"/api/v1/integrations/{context.integration.id}/catalog/sync",
                headers={"Idempotency-Key": "   "},
            )
            assert response.status_code in {400, 422}
            assert db.scalar(
                select(func.count()).select_from(CatalogIngestionRun).where(
                    CatalogIngestionRun.integration_id == context.integration.id
                )
            ) == 0
            assert len(replies.requests) == 0
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_catalog_product_absent_from_later_snapshot_is_not_deleted_or_deactivated(monkeypatch):
    owner_id = None
    db = SessionLocal()
    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-absence",
            external_store_id="store-absence",
        )
        owner_id = context.owner.id
        first_payload = _alpha_payload(
            "merchant-absence",
            "store-absence",
            [
                _alpha_item("still-present", "Still present", price="10.00"),
                _alpha_item("not-in-next-snapshot", "Must remain", price="20.00"),
            ],
        )
        later_payload = _alpha_payload(
            "merchant-absence",
            "store-absence",
            [_alpha_item(
                "still-present", "Updated present", price="11.00",
                updated_at="2026-12-11T10:05:00Z",
            )],
            "2026-12-11T10:05:00Z",
        )
        replies = PartnerReplyQueue(
            [PartnerReply(payload=first_payload), PartnerReply(payload=later_payload)]
        )
        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, "alpha")
            first = trigger_catalog_sync(client, context.integration.id, "absence-first")
            second = trigger_catalog_sync(client, context.integration.id, "absence-second")
            assert first["status"] == second["status"] == "completed"
            retained = db.scalar(
                select(CatalogProduct).where(
                    CatalogProduct.integration_id == context.integration.id,
                    CatalogProduct.external_product_id == "not-in-next-snapshot",
                )
            )
            assert retained is not None
            assert retained.name == "Must remain"
            assert retained.availability_status == "in_stock"
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_category_identifier_change_without_category_name_uses_new_identifier_fallback(monkeypatch):
    owner_id = None
    db = SessionLocal()
    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-category-patch",
            external_store_id="store-category-patch",
        )
        owner_id = context.owner.id
        initial_item = _alpha_item(
            "category-item", "Category item", price="30.00",
            updated_at="2026-12-11T10:00:00Z",
        )
        initial_item["category_code"] = "old-category"
        initial_item["category_name"] = "Old category"
        updated_item = _alpha_item(
            "category-item", "Category item", price="30.00",
            updated_at="2026-12-11T10:05:00Z",
        )
        updated_item["category_code"] = "new-category"
        updated_item.pop("category_name")
        replies = PartnerReplyQueue(
            [
                PartnerReply(payload=_alpha_payload(
                    "merchant-category-patch", "store-category-patch", [initial_item]
                )),
                PartnerReply(payload=_alpha_payload(
                    "merchant-category-patch", "store-category-patch",
                    [updated_item], "2026-12-11T10:05:00Z"
                )),
            ]
        )
        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, "alpha")
            trigger_catalog_sync(client, context.integration.id, "category-before")
            changed = trigger_catalog_sync(
                client, context.integration.id, "category-after"
            )
            assert changed["status"] == "completed"
            product = db.scalar(
                select(CatalogProduct).where(
                    CatalogProduct.integration_id == context.integration.id,
                    CatalogProduct.external_product_id == "category-item",
                )
            )
            assert product.category.external_category_id == "new-category"
            assert product.category.name == "new-category"
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_catalog_connection_store_cannot_be_reassigned_after_products_exist(monkeypatch):
    owner_id = None
    db = SessionLocal()
    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-store-lock",
            external_store_id="store-original",
        )
        owner_id = context.owner.id
        second_store = Store(
            merchant_id=context.merchant.id,
            external_store_id="store-replacement",
            name="Replacement store",
            currency_code="INR",
        )
        db.add(second_store)
        db.commit()
        replies = PartnerReplyQueue(
            [
                PartnerReply(payload=_alpha_payload(
                    "merchant-store-lock",
                    "store-original",
                    [_alpha_item("store-locked-product", "Locked product", price="9.00")],
                ))
            ]
        )
        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, "alpha")
            run = trigger_catalog_sync(
                client, context.integration.id, "store-reassignment-product"
            )
            assert run["status"] == "completed"
            response = client.put(
                f"/api/v1/integrations/{context.integration.id}/catalog-connection",
                json={
                    "merchant_id": str(context.merchant.id),
                    "store_id": str(second_store.id),
                    "partner_type": "alpha",
                    "is_enabled": True,
                },
            )
            assert response.status_code == 409
            # The current API has no connection-read route; verify the persisted
            # connection and product linkage directly instead.
            assert db.get(type(context.store), context.store.id) is not None
            assert db.scalar(
                select(CatalogConnection.store_id).where(
                    CatalogConnection.integration_id == context.integration.id
                )
            ) == context.store.id
            assert db.scalar(
                select(CatalogProduct.store_id).where(
                    CatalogProduct.integration_id == context.integration.id
                )
            ) == context.store.id
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_catalog_data_and_history_are_not_visible_to_a_different_owner(monkeypatch):
    owner_id = None
    other_owner_id = None
    db = SessionLocal()
    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-cross-owner",
            external_store_id="store-cross-owner",
        )
        owner_id = context.owner.id
        other = User(
            email=f"{uuid.uuid4()}@example.test",
            hashed_password="catalog-cross-owner-test",
            full_name="Other owner",
        )
        db.add(other)
        db.commit()
        other_owner_id = other.id
        replies = PartnerReplyQueue(
            [PartnerReply(payload=_alpha_payload(
                "merchant-cross-owner", "store-cross-owner",
                [_alpha_item("private-product", "Private product", price="19.00")]
            ))]
        )
        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, "alpha")
            run = trigger_catalog_sync(
                client, context.integration.id, "cross-owner-original"
            )
            assert run["status"] == "completed"

        with catalog_api_client(
            monkeypatch,
            db,
            context.owner,
            PartnerReplyQueue([]),
            authenticated_user=other,
        ) as other_client:
            products = other_client.get(
                f"/api/v1/integrations/{context.integration.id}/catalog/products"
            )
            history = other_client.get(
                f"/api/v1/integrations/{context.integration.id}/catalog/ingestions"
            )
            detail = other_client.get(
                f"/api/v1/integrations/{context.integration.id}/catalog/ingestions/{run['id']}"
            )
            assert products.status_code == 404
            assert history.status_code == 404
            assert detail.status_code == 404
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)
        delete_owner(other_owner_id)


def test_conflicting_idempotency_key_reuse_after_connection_identity_change_is_rejected(
    monkeypatch,
):
    owner_id = None
    db = SessionLocal()
    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-key-first",
            external_store_id="store-key-first",
        )
        owner_id = context.owner.id
        second_merchant = Merchant(
            owner_id=context.owner.id,
            external_merchant_id="merchant-key-second",
            name="Second merchant",
        )
        db.add(second_merchant)
        db.flush()
        second_store = Store(
            merchant_id=second_merchant.id,
            external_store_id="store-key-second",
            name="Second store",
            currency_code="INR",
        )
        db.add(second_store)
        db.commit()
        second_context = type(context)(
            owner=context.owner,
            integration=context.integration,
            merchant=second_merchant,
            store=second_store,
        )
        first_snapshot = _alpha_payload(
            "merchant-key-first", "store-key-first", []
        )
        replies = PartnerReplyQueue([PartnerReply(payload=first_snapshot)])
        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, "alpha")
            first = trigger_catalog_sync(
                client, context.integration.id, "same-key-different-identity"
            )
            assert first["status"] == "completed"

            configure_catalog_connection(client, second_context, "alpha")
            conflict = client.post(
                f"/api/v1/integrations/{context.integration.id}/catalog/sync",
                headers={"Idempotency-Key": "same-key-different-identity"},
            )
            assert conflict.status_code == 409
            assert len(replies.requests) == 1
            history = client.get(
                f"/api/v1/integrations/{context.integration.id}/catalog/ingestions"
            )
            assert history.status_code == 200
            assert history.json()["meta"]["total"] == 1
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_equal_timestamp_identical_product_is_unchanged_and_conflicting_product_is_rejected(
    monkeypatch,
):
    owner_id = None
    db = SessionLocal()
    try:
        context = create_catalog_context(
            db,
            external_merchant_id="merchant-equal-time",
            external_store_id="store-equal-time",
        )
        owner_id = context.owner.id
        timestamp = "2026-12-11T10:00:00Z"
        initial = _alpha_payload(
            "merchant-equal-time",
            "store-equal-time",
            [
                _alpha_item(
                    "equal-time-product",
                    "Original product",
                    price="20.00",
                    updated_at=timestamp,
                )
            ],
            timestamp,
        )
        identical = deepcopy(initial)
        conflicting = _alpha_payload(
            "merchant-equal-time",
            "store-equal-time",
            [
                _alpha_item(
                    "equal-time-product",
                    "Conflicting same-version product",
                    price="21.00",
                    updated_at=timestamp,
                )
            ],
            timestamp,
        )
        replies = PartnerReplyQueue(
            [
                PartnerReply(payload=initial),
                PartnerReply(payload=identical),
                PartnerReply(payload=conflicting),
            ]
        )
        with catalog_api_client(monkeypatch, db, context.owner, replies) as client:
            configure_catalog_connection(client, context, "alpha")
            first = trigger_catalog_sync(
                client, context.integration.id, "equal-timestamp-first"
            )
            same = trigger_catalog_sync(
                client, context.integration.id, "equal-timestamp-same"
            )
            conflict = trigger_catalog_sync(
                client, context.integration.id, "equal-timestamp-conflict"
            )

            assert first["status"] == "completed"
            assert same["status"] == "completed"
            assert same["successful_record_count"] == 1
            assert same["skipped_record_count"] == 0
            same_detail = client.get(
                f"/api/v1/integrations/{context.integration.id}/catalog/ingestions/{same['id']}"
            )
            assert same_detail.status_code == 200
            assert same_detail.json()["records"][0]["outcome_status"] == "unchanged"
            assert conflict["status"] == "completed_with_errors"
            assert conflict["rejected_record_count"] == 1
            detail = client.get(
                f"/api/v1/integrations/{context.integration.id}/catalog/ingestions/{conflict['id']}"
            )
            assert detail.status_code == 200
            assert "source_version_conflict" in detail.json()["records"][0]["validation_errors"][0]["code"]

            product = db.scalar(
                select(CatalogProduct).where(
                    CatalogProduct.integration_id == context.integration.id,
                    CatalogProduct.external_product_id == "equal-time-product",
                )
            )
            assert product.name == "Original product"
            assert product.price_amount == Decimal("20.00")
            assert len(replies.requests) == 3
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)
