"""
Webhook business logic: registration, event triggering, delivery log
retrieval, and manual retry of failed deliveries.

Two very different callers use this service:
  - A human User (JWT) managing webhook registrations and viewing
    delivery logs from the dashboard.
  - An Integration (API key) triggering an event, which is the
    machine-facing action that actually causes webhooks to fire.
Routes enforce which auth mechanism applies to which endpoint; this
service just takes whichever ownership id is relevant per method.
"""

import secrets
import uuid

from sqlalchemy.orm import Session

from app.exceptions.custom_exceptions import (
    IntegrationNotFoundError,
    WebhookDeliveryNotFoundError,
    WebhookNotFoundError,
)
from app.models.integration import Integration
from app.models.webhook import Webhook
from app.models.webhook_delivery import DeliveryStatus, WebhookDelivery
from app.repositories.integration_repository import IntegrationRepository
from app.repositories.webhook_repository import WebhookDeliveryRepository, WebhookRepository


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
    ) -> Webhook:
        self._get_owned_integration(integration_id, owner_id)
        signing_secret = secrets.token_urlsafe(32)
        return self.repo.create(
            integration_id=integration_id,
            target_url=target_url,
            event_type=event_type,
            signing_secret=signing_secret,
        )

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
        self, *, integration: Integration, event_type: str, payload: dict
    ) -> list[WebhookDelivery]:
        """
        Called by an authenticated Integration (API key) to fire an
        event. Fans out to every active webhook subscribed to this
        event_type: creates a pending delivery row per webhook and
        enqueues a background job for each. Returns immediately —
        actual HTTP delivery happens asynchronously in the worker.
        """
        webhooks = self.repo.list_active_for_event(integration.id, event_type)
        deliveries: list[WebhookDelivery] = []

        # Imported lazily to avoid a circular import between this
        # service and the worker module at load time.
        from app.workers.webhook_delivery_job import deliver_webhook
        from app.workers.worker import get_delivery_queue

        queue = get_delivery_queue()

        for webhook in webhooks:
            delivery = self.delivery_repo.create(
                webhook_id=webhook.id, event_type=event_type, payload=payload
            )
            queue.enqueue(deliver_webhook, str(delivery.id))
            deliveries.append(delivery)

        return deliveries

    def list_deliveries(
        self,
        *,
        integration_id: uuid.UUID,
        owner_id: uuid.UUID,
        webhook_id: uuid.UUID,
        limit: int,
        offset: int,
    ) -> tuple[list[WebhookDelivery], int]:
        self._get_owned_integration(integration_id, owner_id)
        webhook = self.repo.get_by_id_for_integration(webhook_id, integration_id)
        if webhook is None:
            raise WebhookNotFoundError(f"Webhook '{webhook_id}' not found.")
        return self.delivery_repo.list_for_webhook(webhook_id, limit=limit, offset=offset)

    def retry_delivery(
        self,
        *,
        integration_id: uuid.UUID,
        owner_id: uuid.UUID,
        webhook_id: uuid.UUID,
        delivery_id: uuid.UUID,
    ) -> WebhookDelivery:
        """
        Manually re-enqueues a failed or exhausted delivery, creating a
        fresh attempt row (attempt_number reset to 1 for this manual
        retry chain) rather than mutating the original — preserving
        the original attempt history untouched.
        """
        self._get_owned_integration(integration_id, owner_id)
        webhook = self.repo.get_by_id_for_integration(webhook_id, integration_id)
        if webhook is None:
            raise WebhookNotFoundError(f"Webhook '{webhook_id}' not found.")

        original = self.delivery_repo.get_by_id(delivery_id)
        if original is None or original.webhook_id != webhook_id:
            raise WebhookDeliveryNotFoundError(f"Delivery '{delivery_id}' not found.")

        if original.status not in (DeliveryStatus.FAILED, DeliveryStatus.EXHAUSTED):
            raise WebhookDeliveryNotFoundError(
                "Only failed or exhausted deliveries can be retried."
            )

        from app.workers.webhook_delivery_job import deliver_webhook
        from app.workers.worker import get_delivery_queue

        new_delivery = self.delivery_repo.create(
            webhook_id=webhook_id, event_type=original.event_type, payload=original.payload
        )
        get_delivery_queue().enqueue(deliver_webhook, str(new_delivery.id))
        return new_delivery
