"""HTTP acceptance regressions for authenticated management operations.

These tests deliberately use the real FastAPI app, PostgreSQL persistence and
Alembic-created schema. Partner/DNS behaviour is isolated at the HTTP URL
validation boundary; no external HTTP service is contacted.
"""
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import update

from app.core.config import settings
from app.core.database import SessionLocal
from app.main import create_app
from app.models.user import User
from app.models.webhook_delivery import DeliveryStatus, WebhookDelivery


def _register(client: TestClient, label: str) -> tuple[uuid.UUID, str]:
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"{label}-{uuid.uuid4()}@example.com",
            "password": "correct-horse-battery-1",
            "full_name": f"{label} Test User",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return uuid.UUID(body["user"]["id"]), body["tokens"]["access_token"]


def _delete_user(user_id: uuid.UUID) -> None:
    db = SessionLocal()
    try:
        user = db.get(User, user_id)
        if user is not None:
            db.delete(user)
            db.commit()
    finally:
        db.close()


def _create_integration(client: TestClient, access_token: str) -> uuid.UUID:
    response = client.post(
        "/api/v1/integrations",
        headers={"Authorization": f"Bearer {access_token}"},
        json={"name": "HTTP regression integration", "description": "test fixture"},
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["id"])


def _create_api_key(
    client: TestClient, access_token: str, integration_id: uuid.UUID
) -> tuple[uuid.UUID, str]:
    response = client.post(
        f"/api/v1/integrations/{integration_id}/api-keys",
        headers={"Authorization": f"Bearer {access_token}"},
        json={"name": "acceptance key"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return uuid.UUID(body["id"]), body["raw_key"]


def test_api_key_http_lifecycle_and_tenant_boundaries(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", False)
    app = create_app()
    owner_id = other_user_id = None

    with TestClient(app) as client:
        try:
            owner_id, owner_token = _register(client, "owner")
            other_user_id, other_token = _register(client, "other")

            unauthenticated = client.get("/api/v1/integrations")
            assert unauthenticated.status_code == 401

            integration_id = _create_integration(client, owner_token)
            other_headers = {"Authorization": f"Bearer {other_token}"}
            assert client.get(
                f"/api/v1/integrations/{integration_id}", headers=other_headers
            ).status_code == 404

            hidden_key_create = client.post(
                f"/api/v1/integrations/{integration_id}/api-keys",
                headers=other_headers,
                json={"name": "must not be created"},
            )
            assert hidden_key_create.status_code == 404

            owner_headers = {"Authorization": f"Bearer {owner_token}"}
            original_id, original_secret = _create_api_key(
                client, owner_token, integration_id
            )

            listed = client.get(
                f"/api/v1/integrations/{integration_id}/api-keys",
                headers=owner_headers,
            )
            assert listed.status_code == 200
            assert len(listed.json()) == 1
            assert listed.json()[0]["id"] == str(original_id)
            assert "raw_key" not in listed.json()[0]
            assert original_secret not in listed.text

            rotated = client.post(
                f"/api/v1/integrations/{integration_id}/api-keys/{original_id}/rotate",
                headers=owner_headers,
            )
            assert rotated.status_code == 200, rotated.text
            rotated_body = rotated.json()
            rotated_id = uuid.UUID(rotated_body["id"])
            rotated_secret = rotated_body["raw_key"]
            assert rotated_id != original_id
            assert rotated_secret != original_secret

            after_rotation = client.get(
                f"/api/v1/integrations/{integration_id}/api-keys",
                headers=owner_headers,
            )
            rows = {row["id"]: row for row in after_rotation.json()}
            assert rows[str(original_id)]["is_active"] is False
            assert rows[str(rotated_id)]["is_active"] is True

            trigger_url = "/api/v1/events/trigger"
            event = {"event_type": "catalog.test", "payload": {"version": 1}}
            old_key_response = client.post(
                trigger_url,
                headers={
                    "X-API-Key": original_secret,
                    "Idempotency-Key": f"old-key-{uuid.uuid4()}",
                },
                json=event,
            )
            assert old_key_response.status_code == 401

            active_key_response = client.post(
                trigger_url,
                headers={
                    "X-API-Key": rotated_secret,
                    "Idempotency-Key": f"active-key-{uuid.uuid4()}",
                },
                json=event,
            )
            assert active_key_response.status_code == 202, active_key_response.text

            deleted = client.delete(
                f"/api/v1/integrations/{integration_id}/api-keys/{rotated_id}",
                headers=owner_headers,
            )
            assert deleted.status_code == 204

            revoked_response = client.post(
                trigger_url,
                headers={
                    "X-API-Key": rotated_secret,
                    "Idempotency-Key": f"deleted-key-{uuid.uuid4()}",
                },
                json=event,
            )
            assert revoked_response.status_code == 401
        finally:
            if owner_id is not None:
                _delete_user(owner_id)
            if other_user_id is not None:
                _delete_user(other_user_id)


def test_webhook_http_lifecycle_history_idempotency_and_manual_retry(monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", False)
    monkeypatch.setattr(
        "app.schemas.webhook.validate_public_http_url",
        lambda *_args, **_kwargs: None,
    )
    app = create_app()
    owner_id = other_user_id = None

    with TestClient(app) as client:
        try:
            owner_id, owner_token = _register(client, "webhook-owner")
            other_user_id, other_token = _register(client, "webhook-other")
            integration_id = _create_integration(client, owner_token)
            key_id, api_key = _create_api_key(client, owner_token, integration_id)
            del key_id

            owner_headers = {"Authorization": f"Bearer {owner_token}"}
            other_headers = {"Authorization": f"Bearer {other_token}"}
            create_webhook = client.post(
                f"/api/v1/integrations/{integration_id}/webhooks",
                headers=owner_headers,
                json={
                    "target_url": "https://hooks.example.test/catalog",
                    "event_type": "catalog.updated",
                },
            )
            assert create_webhook.status_code == 201, create_webhook.text
            webhook_body = create_webhook.json()
            webhook_id = uuid.UUID(webhook_body["id"])
            assert webhook_body["signing_secret"]

            other_webhook_list = client.get(
                f"/api/v1/integrations/{integration_id}/webhooks",
                headers=other_headers,
            )
            assert other_webhook_list.status_code == 404

            webhook_list = client.get(
                f"/api/v1/integrations/{integration_id}/webhooks",
                headers=owner_headers,
            )
            assert webhook_list.status_code == 200
            assert len(webhook_list.json()) == 1
            assert "signing_secret" not in webhook_list.json()[0]
            assert webhook_body["signing_secret"] not in webhook_list.text

            idempotency_key = f"catalog-publish-{uuid.uuid4()}"
            trigger_headers = {
                "X-API-Key": api_key,
                "Idempotency-Key": idempotency_key,
            }
            event = {
                "event_type": "catalog.updated",
                "payload": {"catalog_version": 3, "items": [{"sku": "sku-1"}]},
            }
            first_trigger = client.post(
                "/api/v1/events/trigger", headers=trigger_headers, json=event
            )
            second_trigger = client.post(
                "/api/v1/events/trigger", headers=trigger_headers, json=event
            )
            assert first_trigger.status_code == 202, first_trigger.text
            assert second_trigger.status_code == 202, second_trigger.text
            first_body = first_trigger.json()
            assert first_body["deliveries_created"] == 1
            assert second_trigger.json()["delivery_ids"] == first_body["delivery_ids"]
            original_delivery_id = uuid.UUID(first_body["delivery_ids"][0])
            event_id = uuid.UUID(first_body["event_ids"][0])

            db = SessionLocal()
            try:
                db.execute(
                    update(WebhookDelivery)
                    .where(WebhookDelivery.id == original_delivery_id)
                    .values(
                        status=DeliveryStatus.EXHAUSTED,
                        response_status_code=503,
                        error_message="controlled acceptance failure",
                    )
                )
                db.commit()
            finally:
                db.close()

            history_url = (
                f"/api/v1/integrations/{integration_id}/webhooks/"
                f"{webhook_id}/deliveries"
            )
            hidden_history = client.get(history_url, headers=other_headers)
            assert hidden_history.status_code == 404
            hidden_retry = client.post(
                f"{history_url}/{original_delivery_id}/retry",
                headers=other_headers,
            )
            assert hidden_retry.status_code == 404

            history = client.get(history_url, headers=owner_headers)
            assert history.status_code == 200, history.text
            assert history.json()["meta"]["total"] == 1
            assert history.json()["items"][0]["id"] == str(original_delivery_id)
            assert history.json()["items"][0]["status"] == "exhausted"

            retry = client.post(
                f"{history_url}/{original_delivery_id}/retry",
                headers=owner_headers,
            )
            assert retry.status_code == 202, retry.text
            retry_body = retry.json()
            assert retry_body["id"] != str(original_delivery_id)
            assert retry_body["event_id"] == str(event_id)
            assert retry_body["status"] == "pending"

            expanded_history = client.get(history_url, headers=owner_headers)
            assert expanded_history.status_code == 200
            assert expanded_history.json()["meta"]["total"] == 2
            assert {row["event_id"] for row in expanded_history.json()["items"]} == {
                str(event_id)
            }

            deactivated = client.delete(
                f"/api/v1/integrations/{integration_id}/webhooks/{webhook_id}",
                headers=owner_headers,
            )
            assert deactivated.status_code == 204

            after_deactivation = client.get(
                f"/api/v1/integrations/{integration_id}/webhooks",
                headers=owner_headers,
            )
            assert after_deactivation.status_code == 200
            assert len(after_deactivation.json()) == 1
            assert after_deactivation.json()[0]["is_active"] is False

            no_active_delivery = client.post(
                "/api/v1/events/trigger",
                headers={
                    "X-API-Key": api_key,
                    "Idempotency-Key": f"after-deactivation-{uuid.uuid4()}",
                },
                json=event,
            )
            assert no_active_delivery.status_code == 202
            assert no_active_delivery.json()["deliveries_created"] == 0
        finally:
            if owner_id is not None:
                _delete_user(owner_id)
            if other_user_id is not None:
                _delete_user(other_user_id)
