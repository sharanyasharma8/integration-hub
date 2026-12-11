"""End-to-end catalog acceptance using the actual Alpha/Beta adapters and PostgreSQL."""

from __future__ import annotations

import uuid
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
from app.models.catalog_ingestion import CatalogIngestionRun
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


@pytest.fixture(autouse=True)
def require_integrated_catalog_stack():
    pytest.importorskip("app.routes.v1.catalog")
    pytest.importorskip("app.partners.client")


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
                    f"/api/v1/integrations/{context.integration.id}/catalog/products"
                )
                assert products.status_code == 200
                assert products.json()["meta"]["total"] == 3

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
        beta_integration = create_additional_integration(db, context.owner, "Beta equivalent")
        beta_context = type(context)(
            owner=context.owner,
            integration=beta_integration,
            merchant=context.merchant,
            store=context.store,
        )
        replies = PartnerReplyQueue(
            [
                PartnerReply(payload=load_partner_fixture("alpha_equivalent.json")),
                PartnerReply(payload=load_partner_fixture("beta_equivalent.json")),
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
            assert detail.json()["records"] == []
    finally:
        db.rollback()
        db.close()
        delete_owner(owner_id)


def test_catalog_products_and_completion_outbox_roll_back_together_on_commit_failure(
    monkeypatch,
):
    owner_id = None
    db = SessionLocal()
    commit_count = 0

    def fail_catalog_commit(session):
        nonlocal commit_count
        commit_count += 1
        if commit_count == 2:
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
            persisted = db.get(CatalogIngestionRun, uuid.UUID(run["id"]))
            assert persisted.status == "failed"
            assert persisted.successful_record_count == 0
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
