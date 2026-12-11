"""Shared PostgreSQL and deterministic partner HTTP helpers for catalog acceptance."""

from __future__ import annotations

import json
import uuid
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.core.database import SessionLocal


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
PARTNER_FIXTURES = REPOSITORY_ROOT / "tests" / "fixtures" / "partners"


@dataclass(frozen=True)
class PartnerReply:
    status_code: int = 200
    payload: Any = None
    headers: dict[str, str] = field(default_factory=dict)


class PartnerReplyQueue:
    """One-shot deterministic HTTP responses; no socket or public internet access."""

    def __init__(self, replies: list[PartnerReply | BaseException | str]) -> None:
        self.replies = deque(replies)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if not self.replies:
            raise AssertionError("Partner HTTP simulator received an unexpected extra request.")
        reply = self.replies.popleft()
        if reply == "timeout":
            raise httpx.ReadTimeout("controlled partner timeout", request=request)
        if isinstance(reply, BaseException):
            raise reply
        if not isinstance(reply, PartnerReply):
            raise TypeError(f"Unsupported controlled partner response: {type(reply)!r}")
        return httpx.Response(
            reply.status_code,
            json=reply.payload,
            headers={"Content-Type": "application/json", **reply.headers},
            request=request,
        )


def load_partner_fixture(filename: str) -> dict[str, Any]:
    path = PARTNER_FIXTURES / filename
    with path.open("r", encoding="utf-8") as stream:
        return json.load(stream)


def _alpha_payload(
    merchant_id: str,
    store_id: str,
    items: list[dict],
    catalog_time: str = "2026-12-11T10:00:00Z",
) -> dict:
    return {
        "merchant_id": merchant_id,
        "store_id": store_id,
        "schema_version": "alpha-v1",
        "catalog_updated_at": catalog_time,
        "items": items,
    }


def _alpha_item(
    product_id: str,
    name: str,
    *,
    price: str = "49.00",
    updated_at: str = "2026-12-11T10:00:00Z",
    description: str | None = "Original description",
    include_description: bool = True,
    variants: list[dict] | None = None,
    modifier_groups: list[dict] | None = None,
) -> dict:
    item = {
        "product_id": product_id,
        "product_name": name,
        "product_price": price,
        "currency": "INR",
        "stock_status": "in_stock",
        "category_code": "general",
        "category_name": "General",
        "updated_at": updated_at,
    }
    if include_description:
        item["description"] = description
    if variants is not None:
        item["variants"] = variants
    if modifier_groups is not None:
        item["modifier_groups"] = modifier_groups
    return item


def create_catalog_context(
    db: Session,
    *,
    external_merchant_id: str,
    external_store_id: str,
) -> SimpleNamespace:
    from app.models.integration import Integration
    from app.models.merchant import Merchant
    from app.models.store import Store
    from app.models.user import User

    owner = User(
        email=f"{uuid.uuid4()}@example.test",
        hashed_password="catalog-acceptance-test",
        full_name="Catalog acceptance",
    )
    db.add(owner)
    db.flush()

    integration = Integration(owner_id=owner.id, name="Catalog acceptance integration")
    db.add(integration)
    db.flush()

    merchant = Merchant(
        owner_id=owner.id,
        external_merchant_id=external_merchant_id,
        name="Acceptance merchant",
    )
    db.add(merchant)
    db.flush()

    store = Store(
        merchant_id=merchant.id,
        external_store_id=external_store_id,
        name="Acceptance store",
        currency_code="INR",
    )
    db.add(store)
    db.commit()

    return SimpleNamespace(
        owner=owner,
        integration=integration,
        merchant=merchant,
        store=store,
    )


def create_additional_integration(db: Session, owner: Any, name: str):
    from app.models.integration import Integration

    integration = Integration(owner_id=owner.id, name=name)
    db.add(integration)
    db.commit()
    db.refresh(integration)
    return integration


def delete_owner(owner_id: uuid.UUID | None) -> None:
    if owner_id is None:
        return
    from app.models.user import User

    cleanup = SessionLocal()
    try:
        cleanup.execute(delete(User).where(User.id == owner_id))
        cleanup.commit()
    finally:
        cleanup.close()


class _RateLimitRedis:
    def __init__(self, results: list[tuple[int, int]] | None = None) -> None:
        self.results = deque(results or [])

    def eval(self, *_args: Any) -> tuple[int, int]:
        if self.results:
            return self.results.popleft()
        return 1, 60


class _EmptyQueue:
    count = 0


@contextmanager
def catalog_api_client(
    monkeypatch: Any,
    db: Session,
    owner: Any,
    partner_replies: PartnerReplyQueue,
    *,
    retry_delays: list[float] | None = None,
    authenticated_user: Any | None = None,
    rate_limit_results: list[tuple[int, int]] | None = None,
) -> Iterator[TestClient]:
    """Build the real app/service/adapters with only partner HTTP made deterministic."""
    import app.core.rate_limit as rate_limit
    import app.routes.v1.catalog as catalog_routes
    import app.routes.v1.metrics as metrics_routes
    from app.core.database import get_db
    from app.core.deps import get_current_user
    from app.main import create_app
    from app.partners.client import PartnerHttpClient
    from app.services.catalog_ingestion_service import CatalogIngestionService

    delays = retry_delays if retry_delays is not None else []

    def client_factory(endpoint: str, **kwargs: Any):
        return PartnerHttpClient(
            endpoint,
            transport=httpx.MockTransport(partner_replies),
            **kwargs,
        )

    partner_settings = SimpleNamespace(
        PARTNER_ALPHA_CATALOG_URL="https://alpha.partner.test/catalog",
        PARTNER_BETA_CATALOG_URL="https://beta.partner.test/catalog",
        PARTNER_CONNECT_TIMEOUT_SECONDS=1.0,
        PARTNER_READ_TIMEOUT_SECONDS=2.0,
        PARTNER_WRITE_TIMEOUT_SECONDS=1.0,
        PARTNER_POOL_TIMEOUT_SECONDS=1.0,
        PARTNER_RESPONSE_MAX_BYTES=1_048_576,
    )

    def service_factory(session: Session) -> CatalogIngestionService:
        return CatalogIngestionService(
            session,
            client_factory=client_factory,
            partner_settings=partner_settings,
            sleep=delays.append,
            random_fn=lambda: 0.5,
        )

    monkeypatch.setattr(catalog_routes, "CatalogIngestionService", service_factory)
    redis_stub = _RateLimitRedis(rate_limit_results)
    monkeypatch.setattr(rate_limit, "get_redis_connection", lambda: redis_stub)
    monkeypatch.setattr(metrics_routes, "get_delivery_queue", lambda: _EmptyQueue())

    app = create_app()
    request_user = authenticated_user if authenticated_user is not None else owner
    app.dependency_overrides[get_current_user] = lambda: request_user

    def override_db() -> Iterator[Session]:
        yield db

    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


def configure_catalog_connection(client: TestClient, context: SimpleNamespace, partner_type: str):
    response = client.put(
        f"/api/v1/integrations/{context.integration.id}/catalog-connection",
        json={
            "merchant_id": str(context.merchant.id),
            "store_id": str(context.store.id),
            "partner_type": partner_type,
            "is_enabled": True,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def trigger_catalog_sync(
    client: TestClient,
    integration_id: uuid.UUID,
    idempotency_key: str,
):
    response = client.post(
        f"/api/v1/integrations/{integration_id}/catalog/sync",
        headers={"Idempotency-Key": idempotency_key},
    )
    assert response.status_code == 200, response.text
    return response.json()
