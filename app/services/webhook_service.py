"""Webhook business logic, including encrypted secrets and transactional outbox writes."""
import secrets
import uuid

from sqlalchemy.orm import Session

from app.exceptions.custom_exceptions import (
    ConflictError, IntegrationNotFoundError, WebhookDeliveryNotFoundError, WebhookNotFoundError,
)
from app.models.integration import Integration
from app.models.webhook import Webhook
from app.models.webhook_delivery import DeliveryStatus, WebhookDelivery
from app.repositories.integration_repository import IntegrationRepository
from app.repositories.webhook_repository import WebhookDeliveryRepository, WebhookRepository
from app.utils.hmac_signer import (
    PAYLOAD_FORMAT_VERSION,
    SUPPORTED_PAYLOAD_FORMAT_VERSIONS,
    serialize_payload,
)
from app.utils.webhook_secrets import encrypt_signing_secret


class WebhookService:
    def __init__(self, db: Session):
        self.db = db
        self.repo = WebhookRepository(db)
        self.delivery_repo = WebhookDeliveryRepository(db)
        self.integration_repo = IntegrationRepository(db)

    def _get_owned_integration(self, integration_id: uuid.UUID, owner_id: uuid.UUID) -> Integration:
        integration = self.integration_repo.get_by_id_for_owner(integration_id, owner_id)
        if integration is None:
            raise IntegrationNotFoundError(f"Integration '{integration_id}' not found.")
        return integration

    def create(
        self, *, integration_id: uuid.UUID, owner_id: uuid.UUID, target_url: str, event_type: str
    ) -> tuple[Webhook, str]:
        self._get_owned_integration(integration_id, owner_id)
        webhook_id = uuid.uuid4()
        signing_secret = secrets.token_urlsafe(32)
        encrypted_secret = encrypt_signing_secret(
            signing_secret, webhook_id=str(webhook_id)
        )
        webhook = self.repo.create(
            webhook_id=webhook_id,
            integration_id=integration_id,
            target_url=target_url,
            event_type=event_type,
            signing_secret=encrypted_secret,
        )
        return webhook, signing_secret

    def list_for_integration(self, *, integration_id: uuid.UUID, owner_id: uuid.UUID) -> list[Webhook]:
        self._get_owned_integration(integration_id, owner_id)
        return self.repo.list_for_integration(integration_id)

    def delete(self, *, integration_id: uuid.UUID, owner_id: uuid.UUID, webhook_id: uuid.UUID) -> None:
        self._get_owned_integration(integration_id, owner_id)
        webhook = self.repo.get_by_id_for_integration(webhook_id, integration_id)
        if webhook is None:
            raise WebhookNotFoundError(f"Webhook '{webhook_id}' not found.")
        self.repo.delete(webhook)

    def trigger_event(
        self, *, integration: Integration, event_type: str, payload: dict,
        idempotency_key: str,
    ) -> list[WebhookDelivery]:
        """Persist JSON and its immutable canonical request bytes as one event intent."""
        if not idempotency_key or len(idempotency_key) > 255:
            raise ConflictError("A non-empty Idempotency-Key of at most 255 characters is required.")
        event_id = uuid.uuid4()
        payload_body = serialize_payload(payload)
        webhooks = self.repo.list_active_for_event(integration.id, event_type)
        deliveries: list[WebhookDelivery] = []
        try:
            for webhook in webhooks:
                delivery, created = self.delivery_repo.create_or_get_idempotent(
                    webhook_id=webhook.id, event_type=event_type, payload=payload,
                    idempotency_key=idempotency_key, event_id=event_id,
                    payload_body=payload_body,
                    payload_format_version=PAYLOAD_FORMAT_VERSION,
                )
                if not created:
                    if delivery.event_type != event_type or delivery.payload != payload:
                        raise ConflictError("Idempotency-Key was already used with a different event payload.")
                    if delivery.payload_format_version not in SUPPORTED_PAYLOAD_FORMAT_VERSIONS:
                        raise ConflictError("Existing delivery has an unsupported payload format version.")
                    if (
                        delivery.payload_format_version == PAYLOAD_FORMAT_VERSION
                        and delivery.payload_body != payload_body
                    ):
                        raise ConflictError("Existing delivery has inconsistent canonical payload bytes.")
                deliveries.append(delivery)
            self.db.commit()
            for delivery in deliveries:
                self.db.refresh(delivery)
        except Exception:
            self.db.rollback()
            raise
        return deliveries

    def list_deliveries(
        self, *, integration_id: uuid.UUID, owner_id: uuid.UUID, webhook_id: uuid.UUID,
        limit: int, offset: int,
    ) -> tuple[list[WebhookDelivery], int]:
        self._get_owned_integration(integration_id, owner_id)
        webhook = self.repo.get_by_id_for_integration(webhook_id, integration_id)
        if webhook is None:
            raise WebhookNotFoundError(f"Webhook '{webhook_id}' not found.")
        return self.delivery_repo.list_for_webhook(webhook_id, limit=limit, offset=offset)

    def retry_delivery(
        self, *, integration_id: uuid.UUID, owner_id: uuid.UUID,
        webhook_id: uuid.UUID, delivery_id: uuid.UUID,
    ) -> WebhookDelivery:
        self._get_owned_integration(integration_id, owner_id)
        webhook = self.repo.get_by_id_for_integration(webhook_id, integration_id)
        if webhook is None:
            raise WebhookNotFoundError(f"Webhook '{webhook_id}' not found.")
        original = self.delivery_repo.get_by_id(delivery_id)
        if original is None or original.webhook_id != webhook_id:
            raise WebhookDeliveryNotFoundError(f"Delivery '{delivery_id}' not found.")
        if original.status not in (DeliveryStatus.FAILED, DeliveryStatus.EXHAUSTED):
            raise WebhookDeliveryNotFoundError("Only failed or exhausted deliveries can be retried.")
        return self.delivery_repo.create(
            webhook_id=webhook_id, event_type=original.event_type,
            payload=original.payload, payload_body=original.payload_body,
            payload_format_version=original.payload_format_version,
            event_id=original.event_id,
        )
