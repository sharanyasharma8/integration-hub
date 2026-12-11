"""Authenticated API contract tests for catalog routes and ownership."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import delete

import app.core.rate_limit as rate_limit
import app.routes.v1.catalog as catalog_routes
from app.core.database import SessionLocal, get_db
from app.core.deps import get_current_user
from app.main import create_app
from app.models.integration import Integration
from app.models.merchant import Merchant
from app.models.store import Store
from app.models.user import User
from app.schemas.catalog import CanonicalCatalogRecord, CanonicalProduct
from app.services.catalog_ingestion_service import CatalogIngestionService


def test_catalog_api_configure_sync_history_quarantine_and_health(monkeypatch):
    owner_id = None
    other_owner_id = None
    db = SessionLocal()
    try:
        owner = User(
            email=f"{uuid.uuid4()}@example.test",
            hashed_password="catalog-api-test",
            full_name="Catalog API",
        )
        db.add(owner)
        db.flush()
        owner_id = owner.id
        other_owner = User(
            email=f"{uuid.uuid4()}@example.test",
            hashed_password="catalog-api-test",
            full_name="Other Catalog API owner",
        )
        db.add(other_owner)
        db.flush()
        other_owner_id = other_owner.id
        integration = Integration(owner_id=owner.id, name="Catalog API integration")
        db.add(integration)
        db.flush()
        merchant = Merchant(
            owner_id=owner.id,
            external_merchant_id="merchant-api-1",
            name="API merchant",
        )
        db.add(merchant)
        db.flush()
        store = Store(
            merchant_id=merchant.id,
            external_store_id="store-api-1",
            name="API store",
            currency_code="INR",
        )
        db.add(store)
        db.commit()

        product = CanonicalProduct.model_validate(
            {
                "external_product_id": "api-item",
                "product_name": "API Item",
                "price_amount": "25.00",
                "currency_code": "INR",
                "availability_status": "in_stock",
                "present_fields": [
                    "product_name",
                    "price_amount",
                    "currency_code",
                    "availability_status",
                ],
            }
        )
        record = CanonicalCatalogRecord(
            record_index=0,
            raw_payload={"product_id": "api-item"},
            product=product,
            adapter_errors=[],
        )
        snapshot = SimpleNamespace(
            external_merchant_id="merchant-api-1",
            external_store_id="store-api-1",
            schema_version="alpha-v1",
            catalog_updated_at=datetime(2026, 12, 11, tzinfo=timezone.utc),
            records=[record],
        )

        class Adapter:
            partner_type = "alpha"
            supported_schema_versions = {"alpha-v1"}

            def normalize(self, payload):
                return snapshot

        class Client:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return None

            def get_json(self):
                return SimpleNamespace(payload={"partner": "fixture"})

        class Redis:
            def __init__(self):
                self.block_namespace = None
                self.keys = []

            def eval(self, *_args):
                key = _args[2]
                self.keys.append(key)
                if self.block_namespace and f":{self.block_namespace}:" in key:
                    return 999, 60
                return 1, 60

        redis = Redis()
        monkeypatch.setattr(rate_limit, "get_redis_connection", lambda: redis)
        service = CatalogIngestionService(
            db,
            adapter_resolver=lambda _partner: Adapter(),
            client_factory=Client,
            partner_settings=SimpleNamespace(
                PARTNER_ALPHA_CATALOG_URL="https://alpha.example.test/catalog",
                PARTNER_CONNECT_TIMEOUT_SECONDS=1,
                PARTNER_READ_TIMEOUT_SECONDS=2,
                PARTNER_WRITE_TIMEOUT_SECONDS=1,
                PARTNER_POOL_TIMEOUT_SECONDS=1,
                PARTNER_RESPONSE_MAX_BYTES=65536,
            ),
        )
        monkeypatch.setattr(catalog_routes, "CatalogIngestionService", lambda _db: service)

        app = create_app()
        app.dependency_overrides[get_current_user] = lambda: owner

        def override_db():
            yield db

        app.dependency_overrides[get_db] = override_db
        with TestClient(app) as client:
            configured = client.put(
                f"/api/v1/integrations/{integration.id}/catalog-connection",
                json={
                    "merchant_id": str(merchant.id),
                    "store_id": str(store.id),
                    "partner_type": "alpha",
                    "is_enabled": True,
                },
            )
            assert configured.status_code == 200
            assert configured.json()["external_merchant_id"] == "merchant-api-1"
            assert configured.json()["external_store_id"] == "store-api-1"

            arbitrary_endpoint = client.put(
                f"/api/v1/integrations/{integration.id}/catalog-connection",
                json={
                    "merchant_id": str(merchant.id),
                    "store_id": str(store.id),
                    "partner_type": "alpha",
                    "is_enabled": True,
                    "endpoint_url": "https://attacker.example/catalog",
                },
            )
            assert arbitrary_endpoint.status_code == 422

            blank_key = client.post(
                f"/api/v1/integrations/{integration.id}/catalog/sync",
                headers={"Idempotency-Key": "   "},
            )
            overlong_key = client.post(
                f"/api/v1/integrations/{integration.id}/catalog/sync",
                headers={"Idempotency-Key": "x" * 256},
            )
            assert blank_key.status_code == 422
            assert overlong_key.status_code == 422

            synced = client.post(
                f"/api/v1/integrations/{integration.id}/catalog/sync",
                headers={"Idempotency-Key": "catalog-api-request-1"},
            )
            assert synced.status_code == 200
            run_id = synced.json()["id"]
            assert synced.json()["status"] == "completed"
            assert "request_identity" not in synced.json()["error_info"]

            replay_path = (
                f"/api/v1/integrations/{integration.id}/catalog/"
                f"ingestions/{run_id}/replay"
            )
            redis.block_namespace = "catalog:replay"
            rate_limited_replay = client.post(replay_path)
            assert rate_limited_replay.status_code == 429

            redis.block_namespace = None
            app.dependency_overrides[get_current_user] = lambda: other_owner
            foreign_replay = client.post(replay_path)
            assert foreign_replay.status_code == 404
            app.dependency_overrides[get_current_user] = lambda: owner

            replayed = client.post(replay_path)
            assert replayed.status_code == 200
            assert replayed.json()["replay_of_run_id"] == run_id
            assert any(":catalog:replay:" in key for key in redis.keys)

            history = client.get(
                f"/api/v1/integrations/{integration.id}/catalog/ingestions"
            )
            assert history.status_code == 200
            assert history.json()["meta"]["total"] == 2

            detail = client.get(
                f"/api/v1/integrations/{integration.id}/catalog/ingestions/{run_id}"
            )
            assert detail.status_code == 200
            assert len(detail.json()["records"]) == 1

            products = client.get(
                f"/api/v1/integrations/{integration.id}/catalog/products"
            )
            assert products.status_code == 200
            assert products.json()["items"][0]["external_product_id"] == "api-item"

            quarantine = client.get(
                f"/api/v1/integrations/{integration.id}/catalog/quarantine"
            )
            assert quarantine.status_code == 200
            assert quarantine.json()["meta"]["total"] == 0

            health = client.get(
                f"/api/v1/integrations/{integration.id}/catalog/health"
            )
            assert health.status_code == 200
            assert health.json()["configured"] is True
            assert health.json()["products_count"] == 1

        app.dependency_overrides.clear()
    finally:
        db.rollback()
        db.close()
        for cleanup_owner_id in (owner_id, other_owner_id):
            if cleanup_owner_id is not None:
                cleanup = SessionLocal()
                try:
                    cleanup.execute(delete(User).where(User.id == cleanup_owner_id))
                    cleanup.commit()
                finally:
                    cleanup.close()


def test_catalog_connection_route_does_not_allow_cross_owner_integration(monkeypatch):
    owner_id = None
    other_owner_id = None
    db = SessionLocal()
    try:
        owner = User(
            email=f"{uuid.uuid4()}@example.test",
            hashed_password="catalog-owner-test",
            full_name="Owner A",
        )
        other_owner = User(
            email=f"{uuid.uuid4()}@example.test",
            hashed_password="catalog-owner-test",
            full_name="Owner B",
        )
        db.add_all([owner, other_owner])
        db.flush()
        owner_id = owner.id
        other_owner_id = other_owner.id
        integration = Integration(owner_id=owner.id, name="Owner A integration")
        db.add(integration)
        db.flush()
        merchant = Merchant(
            owner_id=other_owner.id,
            external_merchant_id="foreign-merchant",
            name="Foreign merchant",
        )
        db.add(merchant)
        db.flush()
        store = Store(
            merchant_id=merchant.id,
            external_store_id="foreign-store",
            name="Foreign store",
            currency_code="INR",
        )
        db.add(store)
        db.commit()

        class Adapter:
            partner_type = "alpha"
            supported_schema_versions = {"alpha-v1"}

        service = CatalogIngestionService(
            db,
            adapter_resolver=lambda _partner: Adapter(),
        )
        monkeypatch.setattr(catalog_routes, "CatalogIngestionService", lambda _db: service)

        app = create_app()
        app.dependency_overrides[get_current_user] = lambda: owner

        def override_db():
            yield db

        app.dependency_overrides[get_db] = override_db
        with TestClient(app) as client:
            response = client.put(
                f"/api/v1/integrations/{integration.id}/catalog-connection",
                json={
                    "merchant_id": str(merchant.id),
                    "store_id": str(store.id),
                    "partner_type": "alpha",
                    "is_enabled": True,
                },
            )
        app.dependency_overrides.clear()
        assert response.status_code == 404
    finally:
        db.rollback()
        db.close()
        for user_id in (owner_id, other_owner_id):
            if user_id is not None:
                cleanup = SessionLocal()
                try:
                    cleanup.execute(delete(User).where(User.id == user_id))
                    cleanup.commit()
                finally:
                    cleanup.close()
