"""Synchronous, bounded catalog ingestion orchestration.

Partner I/O is performed before the persistence transaction. A durable run is
reserved first so the request idempotency key is claimed before any external
side effect. Each source record is applied inside a PostgreSQL savepoint; a
bad product does not roll back independent valid products.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import random
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.metrics import (
    CATALOG_INGESTION_DURATION,
    CATALOG_PARTNER_REQUEST_DURATION,
    CATALOG_RETRIES,
)
from app.exceptions.custom_exceptions import (
    ConflictError,
    ForbiddenError,
    IntegrationNotFoundError,
    NotFoundError,
    ValidationAppError,
)
from app.models.catalog import (
    CatalogCategory,
    CatalogProduct,
    ModifierGroup,
    ModifierOption,
    ProductVariant,
)
from app.models.catalog_connection import CatalogConnection
from app.models.catalog_ingestion import CatalogIngestionRecord, CatalogIngestionRun
from app.models.integration import Integration
from app.models.merchant import Merchant
from app.models.store import Store
from app.repositories.catalog_repository import CatalogRepository
from app.repositories.webhook_repository import (
    WebhookDeliveryRepository,
    WebhookRepository,
)
from app.services.catalog_ingestion_lease import (
    CatalogRunLeaseHeartbeat,
    CatalogRunLeaseLostError,
)
from app.services.catalog_quality import (
    CatalogRecordRejected,
    decimal_amount,
    effective_source_timestamp,
    external_product_id,
    record_errors,
    validate_product,
)
from app.utils.hmac_signer import PAYLOAD_FORMAT_VERSION, serialize_payload

logger = logging.getLogger("integrationhub.catalog_ingestion")
EVENT_CATALOG_SYNC_COMPLETED = "catalog.sync.completed"
SUCCESSFUL_OUTCOMES = frozenset({"created", "updated", "unchanged"})


class CatalogTransactionCommitError(RuntimeError):
    """The outer catalog transaction failed and product/outbox writes rolled back."""


class CatalogRetryDeferredError(TimeoutError):
    """A partner Retry-After delay cannot fit inside the current sync budget."""

    def __init__(
        self,
        retry_not_before: datetime,
        retry_after_seconds: float,
    ) -> None:
        super().__init__(
            "Partner requested a later retry; the current synchronous budget cannot honour Retry-After."
        )
        self.retry_not_before = retry_not_before
        self.retry_after_seconds = retry_after_seconds


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _json_value(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _canonical_json(value: Any) -> str:
    return json.dumps(
        _json_value(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def _payload_hash(payload: Any) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _decimal_string(value: Decimal | None) -> str | None:
    return None if value is None else format(value, ".2f")


def _timestamp_string(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


class CatalogIngestionService:
    def __init__(
        self,
        db: Session,
        *,
        adapter_resolver: Callable[[str], Any] | None = None,
        client_factory: Callable[..., Any] | None = None,
        partner_settings: Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
        random_fn: Callable[[], float] = random.random,
        monotonic: Callable[[], float] = time.monotonic,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self.db = db
        self.repo = CatalogRepository(db)
        self.adapter_resolver = adapter_resolver
        self.client_factory = client_factory
        self.partner_settings = partner_settings
        self.sleep = sleep
        self.random_fn = random_fn
        self.monotonic = monotonic
        self.clock = clock

    def _get_adapter(self, partner_type: str) -> Any:
        resolver = self.adapter_resolver
        if resolver is None:
            try:
                from app.partners.registry import get_partner_adapter
            except ImportError as exc:
                raise ValidationAppError(
                    "Partner adapters are not installed on this application revision."
                ) from exc
            resolver = get_partner_adapter
        try:
            return resolver(partner_type)
        except Exception as exc:
            if exc.__class__.__name__ == "PartnerError":
                raise ValidationAppError(
                    "The requested partner type is not registered."
                ) from exc
            raise

    def _get_partner_settings(self) -> Any:
        if self.partner_settings is not None:
            return self.partner_settings
        try:
            from app.partners.settings import get_partner_settings
        except ImportError as exc:
            raise ValidationAppError(
                "Partner endpoint configuration is not installed on this application revision."
            ) from exc
        self.partner_settings = get_partner_settings()
        return self.partner_settings

    def _get_client_factory(self) -> Callable[..., Any]:
        if self.client_factory is not None:
            return self.client_factory
        try:
            from app.partners.client import PartnerHttpClient
        except ImportError as exc:
            raise ValidationAppError(
                "Partner HTTP client is not installed on this application revision."
            ) from exc
        self.client_factory = PartnerHttpClient
        return self.client_factory

    def configure_connection(
        self,
        *,
        integration_id: uuid.UUID,
        owner_id: uuid.UUID,
        merchant_id: uuid.UUID,
        store_id: uuid.UUID,
        partner_type: str,
        is_enabled: bool = True,
    ) -> CatalogConnection:
        integration = self.repo.get_owned_integration(integration_id, owner_id, for_update=True)
        if integration is None:
            raise IntegrationNotFoundError(f"Integration '{integration_id}' not found.")

        merchant = self.repo.get_merchant_for_owner(merchant_id, owner_id)
        if merchant is None:
            raise NotFoundError("Merchant was not found for this integration owner.")
        store = self.repo.get_store_for_merchant(
            store_id,
            merchant_id,
            for_update=True,
        )
        if store is None:
            raise ValidationAppError("Store does not belong to the selected merchant.")
        if not store.is_active:
            raise ValidationAppError("An inactive store cannot be connected for catalog ingestion.")
        if (
            not merchant.external_merchant_id
            or not merchant.external_merchant_id.strip()
            or len(merchant.external_merchant_id) > 255
            or not store.external_store_id
            or not store.external_store_id.strip()
            or len(store.external_store_id) > 255
        ):
            raise ValidationAppError(
                "Merchant and store external identifiers must be non-empty and at most 255 characters."
            )
        other_connection = self.repo.get_other_connection_for_store(
            store_id=store_id,
            integration_id=integration_id,
        )
        if other_connection is not None:
            raise ConflictError(
                "The selected store is already connected to another integration."
            )

        # Serialize configuration changes against the sync reservation lock.
        existing_connection = self.repo.get_connection(integration_id, for_update=True)
        if (
            existing_connection is not None
            and existing_connection.store_id != store_id
            and self.repo.has_products_for_store(
                integration_id=integration_id,
                store_id=existing_connection.store_id,
            )
        ):
            raise ConflictError(
                "Catalog connection cannot be moved to another store while products still reference its current store. "
                "Reconcile or migrate the existing catalog before changing the connection."
            )

        active_run = self.db.execute(
            select(CatalogIngestionRun.id).where(
                CatalogIngestionRun.integration_id == integration_id,
                CatalogIngestionRun.status == "processing",
            ).limit(1)
        ).scalar_one_or_none()
        if active_run is not None:
            raise ConflictError(
                "Catalog connection cannot be changed while a synchronization is processing."
            )

        adapter = self._get_adapter(partner_type)
        registered_type = str(getattr(adapter, "partner_type", "")).strip().lower()
        if registered_type != partner_type.strip().lower():
            raise ValidationAppError("Registered partner adapter identity does not match the requested type.")
        versions = sorted(getattr(adapter, "supported_schema_versions", set()))
        if len(versions) != 1:
            raise ValidationAppError("Partner adapter must declare exactly one current schema version.")

        connection = self.repo.save_connection(
            integration_id=integration_id,
            merchant_id=merchant_id,
            store_id=store_id,
            partner_type=registered_type,
            partner_schema_version=versions[0],
            is_enabled=is_enabled,
        )
        try:
            self.db.commit()
            self.db.refresh(connection)
        except IntegrityError as exc:
            self.db.rollback()
            raise ConflictError(
                "The selected store is already connected to another integration."
            ) from exc
        except Exception:
            self.db.rollback()
            raise
        return connection

    def get_connection(
        self,
        *,
        integration_id: uuid.UUID,
        owner_id: uuid.UUID,
        for_update: bool = False,
    ) -> tuple[Integration, CatalogConnection | None]:
        integration = self.repo.get_owned_integration(integration_id, owner_id)
        if integration is None:
            raise IntegrationNotFoundError(f"Integration '{integration_id}' not found.")
        connection = self.repo.get_connection(integration_id, for_update=for_update)
        return integration, connection

    def _request_identity(
        self,
        integration: Integration,
        connection: CatalogConnection,
        merchant_external_id: str,
        store_external_id: str,
    ) -> str:
        material = {
            "integration_id": str(integration.id),
            "connection_id": str(connection.id),
            "partner_type": connection.partner_type,
            "partner_schema_version": connection.partner_schema_version,
            "external_merchant_id": merchant_external_id,
            "external_store_id": store_external_id,
        }
        return hashlib.sha256(_canonical_json(material).encode("utf-8")).hexdigest()

    def sync(
        self,
        *,
        integration_id: uuid.UUID,
        owner_id: uuid.UUID,
        idempotency_key: str,
    ) -> tuple[CatalogIngestionRun, bool]:
        if not idempotency_key or not idempotency_key.strip() or len(idempotency_key) > 255:
            raise ValidationAppError("Idempotency-Key must contain 1 to 255 non-whitespace characters.")

        integration, connection = self.get_connection(
            integration_id=integration_id, owner_id=owner_id, for_update=True
        )
        if not integration.is_enabled:
            raise ForbiddenError("Catalog ingestion is disabled for this integration.")
        if connection is None:
            raise ValidationAppError("Catalog connection has not been configured.")
        if not connection.is_enabled:
            raise ForbiddenError("Catalog connection is disabled.")

        merchant = self.db.get(Merchant, connection.merchant_id)
        store = self.db.get(Store, connection.store_id)
        if merchant is None or store is None or store.merchant_id != merchant.id:
            raise ValidationAppError("Catalog connection merchant/store association is invalid.")
        if merchant.owner_id != integration.owner_id:
            raise ForbiddenError("Catalog merchant does not belong to the integration owner.")

        adapter = self._get_adapter(connection.partner_type)
        versions = set(getattr(adapter, "supported_schema_versions", set()))
        if connection.partner_schema_version not in versions:
            raise ValidationAppError("Configured partner schema version is no longer supported.")

        identity = self._request_identity(
            integration, connection, merchant.external_merchant_id, store.external_store_id
        )
        run, created = self.repo.reserve_run(
            integration_id=integration_id,
            idempotency_key=idempotency_key,
            partner_schema_version=connection.partner_schema_version,
            request_identity=identity,
            partner_type=connection.partner_type,
            lease_ttl_seconds=int(settings.CATALOG_SYNC_LEASE_TTL_SECONDS),
        )
        if not created:
            return run, True

        lease_token = run.lease_token
        if lease_token is None:
            raise CatalogRunLeaseLostError("New catalog run reservation did not include a lease token.")
        heartbeat = CatalogRunLeaseHeartbeat(
            run_id=run.id,
            lease_token=lease_token,
            lease_ttl_seconds=int(settings.CATALOG_SYNC_LEASE_TTL_SECONDS),
        )
        with heartbeat:
            run_started = self.monotonic()
            retry_count = 0
            raw_payload: Any | None = None
            snapshot: Any | None = None
            self._touch_connection(connection, successful=False)
            try:
                raw_payload, retry_count = self._fetch_with_retries(connection.partner_type)
                snapshot = adapter.normalize(raw_payload)
                self._validate_snapshot_identity(
                    snapshot=snapshot,
                    adapter_partner_type=getattr(adapter, "partner_type", None),
                    connection=connection,
                    merchant_external_id=merchant.external_merchant_id,
                    store_external_id=store.external_store_id,
                )
                result = self._ingest_snapshot(
                    run=run,
                    connection=connection,
                    snapshot=snapshot,
                    raw_payload=raw_payload,
                    retry_count=retry_count,
                    replay_of_run_id=None,
                    lease_token=lease_token,
                )
                CATALOG_INGESTION_DURATION.labels(
                    partner_type=connection.partner_type,
                    status=result.status,
                ).observe(max(0.0, self.monotonic() - run_started))
                return result, False
            except Exception as exc:
                retry_count = max(
                    retry_count,
                    int(getattr(exc, "catalog_retry_count", 0)),
                )
                run = self._finalize_failed_run(
                    run=run,
                    connection=connection,
                    retry_count=retry_count,
                    lease_token=lease_token,
                    error_code=self._safe_error_code(exc),
                    message=self._safe_error_message(exc),
                    raw_payload=raw_payload,
                    received_record_count=len(snapshot.records) if snapshot is not None else 0,
                    transaction_failure=isinstance(exc, CatalogTransactionCommitError),
                    source_records=list(snapshot.records) if snapshot is not None else [],
                    record_error=exc.as_dict() if isinstance(exc, CatalogRecordRejected) else None,
                    retry_not_before=getattr(exc, "retry_not_before", None),
                    retry_after_seconds=getattr(exc, "retry_after_seconds", None),
                )
                CATALOG_INGESTION_DURATION.labels(
                    partner_type=connection.partner_type,
                    status="failed",
                ).observe(max(0.0, self.monotonic() - run_started))
                return run, False

    def _fetch_with_retries(self, partner_type: str) -> tuple[Any, int]:
        partner_config = self._get_partner_settings()
        endpoint_attr = f"PARTNER_{partner_type.upper()}_CATALOG_URL"
        endpoint = getattr(partner_config, endpoint_attr, None)
        if not isinstance(endpoint, str) or not endpoint:
            raise ValueError("Configured partner endpoint is missing.")

        client_factory = self._get_client_factory()
        overall_timeout = float(settings.CATALOG_SYNC_OVERALL_TIMEOUT_SECONDS)
        deadline = self.monotonic() + overall_timeout
        attempts = int(settings.CATALOG_SYNC_MAX_ATTEMPTS)
        retry_count = 0
        retry_classification: str | None = None
        last_error: Exception | None = None

        for attempt in range(attempts):
            remaining = deadline - self.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    "Catalog synchronization exceeded its partner-fetch time budget."
                )
            connect_timeout = min(
                float(partner_config.PARTNER_CONNECT_TIMEOUT_SECONDS), remaining
            )
            read_timeout = min(
                float(partner_config.PARTNER_READ_TIMEOUT_SECONDS), remaining
            )
            write_timeout = min(
                float(partner_config.PARTNER_WRITE_TIMEOUT_SECONDS), remaining
            )
            pool_timeout = min(
                float(partner_config.PARTNER_POOL_TIMEOUT_SECONDS), remaining
            )

            with client_factory(
                endpoint,
                connect_timeout=connect_timeout,
                read_timeout=read_timeout,
                write_timeout=write_timeout,
                pool_timeout=pool_timeout,
                max_response_bytes=int(partner_config.PARTNER_RESPONSE_MAX_BYTES),
                total_timeout=remaining,
            ) as client:
                started = self.monotonic()
                try:
                    # Count a retry only immediately before the HTTP request is
                    # issued, never while sleeping or merely deferring it.
                    if attempt > 0:
                        retry_count += 1
                        CATALOG_RETRIES.labels(
                            partner_type=partner_type,
                            classification=retry_classification or "transient",
                        ).inc()

                    result = client.get_json()
                    CATALOG_PARTNER_REQUEST_DURATION.labels(
                        partner_type=partner_type, outcome="success"
                    ).observe(max(0.0, self.monotonic() - started))
                    if self.monotonic() > deadline:
                        raise TimeoutError(
                            "Catalog synchronization exceeded its partner-fetch time budget."
                        )
                    return result.payload, retry_count
                except Exception as exc:
                    last_error = exc
                    classification = getattr(
                        getattr(exc, "classification", None),
                        "value",
                        getattr(exc, "classification", None),
                    )
                    CATALOG_PARTNER_REQUEST_DURATION.labels(
                        partner_type=partner_type,
                        outcome=str(classification or "error"),
                    ).observe(max(0.0, self.monotonic() - started))
                    retryable = classification in {"transient", "rate_limited"}
                    if not retryable:
                        setattr(exc, "catalog_retry_count", retry_count)
                        raise

                    base = min(
                        float(settings.CATALOG_SYNC_RETRY_MAX_DELAY_SECONDS),
                        float(settings.CATALOG_SYNC_RETRY_BASE_DELAY_SECONDS)
                        * (2**attempt),
                    )
                    jittered = self.random_fn() * base
                    retry_after_value = getattr(exc, "retry_after_seconds", None)
                    retry_after: float | None = None
                    if retry_after_value is not None and not isinstance(
                        retry_after_value, bool
                    ):
                        try:
                            candidate = float(retry_after_value)
                        except (TypeError, ValueError, OverflowError):
                            candidate = None
                        if (
                            candidate is not None
                            and math.isfinite(candidate)
                            and candidate >= 0
                        ):
                            retry_after = candidate

                    # Retry-After is a partner-mandated minimum and is never
                    # clipped to the local exponential-backoff maximum.
                    delay = max(jittered, retry_after or 0.0)
                    remaining = deadline - self.monotonic()
                    attempts_exhausted = attempt + 1 >= attempts

                    # No early synchronous retry or manual replay: persist the
                    # partner's interval as the retry-not-before time.
                    if retry_after is not None and retry_after > 0 and (
                        retry_after >= remaining
                        or delay >= remaining
                        or attempts_exhausted
                    ):
                        deferred = CatalogRetryDeferredError(
                            retry_not_before=self.clock()
                            + timedelta(seconds=retry_after),
                            retry_after_seconds=retry_after,
                        )
                        setattr(deferred, "catalog_retry_count", retry_count)
                        raise deferred from exc

                    if attempts_exhausted:
                        setattr(exc, "catalog_retry_count", retry_count)
                        raise

                    if delay >= remaining:
                        timeout_error = TimeoutError(
                            "Catalog synchronization time budget expired during retry backoff."
                        )
                        setattr(timeout_error, "catalog_retry_count", retry_count)
                        raise timeout_error from exc

                    retry_classification = str(classification)
                    self.sleep(delay)

        if last_error is not None:
            setattr(last_error, "catalog_retry_count", retry_count)
            raise last_error
        raise RuntimeError("Catalog retry loop exited without a result.")

    @staticmethod
    def _validate_snapshot_identity(
        *,
        snapshot: Any,
        adapter_partner_type: object,
        connection: CatalogConnection,
        merchant_external_id: str,
        store_external_id: str,
    ) -> None:
        merchant_id = getattr(snapshot, "external_merchant_id", None)
        store_id = getattr(snapshot, "external_store_id", None)
        schema_version = getattr(snapshot, "schema_version", None)
        if (
            not isinstance(adapter_partner_type, str)
            or not adapter_partner_type.strip()
            or not isinstance(merchant_id, str)
            or not isinstance(store_id, str)
            or not merchant_id.strip()
            or not store_id.strip()
        ):
            raise CatalogRecordRejected(
                "snapshot_identity_metadata_missing",
                "Partner adapter and snapshot must expose partner type and external merchant/store identifiers.",
            )
        if adapter_partner_type != connection.partner_type:
            raise CatalogRecordRejected(
                "partner_type_mismatch", "Partner adapter returned a different partner identity."
            )
        if merchant_id != merchant_external_id:
            raise CatalogRecordRejected(
                "merchant_identity_mismatch",
                "Partner response merchant identifier does not match the configured merchant.",
                "merchant_id",
            )
        if store_id != store_external_id:
            raise CatalogRecordRejected(
                "store_identity_mismatch",
                "Partner response store identifier does not match the configured store.",
                "store_id",
            )
        if schema_version != connection.partner_schema_version:
            raise CatalogRecordRejected(
                "partner_schema_version_mismatch",
                "Partner response schema version does not match the configured connection.",
                "schema_version",
            )

    def _touch_connection(self, connection: CatalogConnection, *, successful: bool) -> None:
        now = self.clock()
        connection.last_sync_at = now
        if successful:
            connection.last_successful_sync_at = now

    def _finalize_failed_run(
        self,
        *,
        run: CatalogIngestionRun,
        connection: CatalogConnection,
        retry_count: int,
        error_code: str,
        message: str,
        raw_payload: Any | None = None,
        received_record_count: int = 0,
        transaction_failure: bool = False,
        source_records: list[Any] | None = None,
        record_error: dict[str, Any] | None = None,
        retry_not_before: datetime | None = None,
        retry_after_seconds: float | None = None,
        lease_token: uuid.UUID | None = None,
    ) -> CatalogIngestionRun:
        expected_token = lease_token or run.lease_token
        self.db.rollback()
        if expected_token is None:
            raise CatalogRunLeaseLostError("Catalog run has no fencing token.")
        owned_run = self.db.execute(
            select(CatalogIngestionRun)
            .where(
                CatalogIngestionRun.id == run.id,
                CatalogIngestionRun.status == "processing",
                CatalogIngestionRun.lease_token == expected_token,
                CatalogIngestionRun.lease_expires_at > func.now(),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if owned_run is None:
            current_run = self.db.execute(
                select(CatalogIngestionRun)
                .where(CatalogIngestionRun.id == run.id)
                .execution_options(populate_existing=True)
            ).scalar_one_or_none()
            if current_run is None:
                raise CatalogRunLeaseLostError("Catalog run no longer exists.")
            return current_run
        run = owned_run
        connection = self.repo.get_connection(run.integration_id, for_update=True) or connection
        run.received_record_count = received_record_count
        if transaction_failure:
            run.successful_record_count = 0
            run.rejected_record_count = 0
            run.skipped_record_count = 0
            run.failed_record_count = received_record_count
        elif source_records and record_error is not None:
            run.successful_record_count = 0
            run.rejected_record_count = len(source_records)
            run.skipped_record_count = 0
            run.failed_record_count = 0
        if raw_payload is not None:
            run.raw_catalog_snapshot = _json_value(raw_payload)
            run.payload_hash = _payload_hash(raw_payload)
        run.status = "failed"
        run.lease_token = None
        run.lease_expires_at = None
        run.completed_at = self.clock()
        run.error_info = {
            **(run.error_info or {}),
            "retry_count": retry_count,
            "error": {"code": error_code, "message": message},
        }
        if retry_not_before is not None:
            run.error_info["retry_deferred"] = True
            run.error_info["retry_not_before"] = _timestamp_string(retry_not_before)
            if retry_after_seconds is not None:
                run.error_info["retry_after_seconds"] = retry_after_seconds
        self._touch_connection(connection, successful=False)
        if transaction_failure:
            validation_errors = [{
                "code": "database_transaction_failed",
                "message": "The catalog transaction rolled back; this source record was not committed.",
            }]
            outcome_status = "failed"
        elif source_records and record_error is not None:
            validation_errors = [record_error]
            outcome_status = "rejected"
        else:
            validation_errors = []
            outcome_status = "failed"
        if source_records and (transaction_failure or record_error is not None):
            for index, source_record in enumerate(source_records):
                self.db.add(
                    CatalogIngestionRecord(
                        run_id=run.id,
                        record_index=getattr(source_record, "record_index", index),
                        external_product_id=external_product_id(source_record),
                        raw_record=_json_value(getattr(source_record, "raw_payload", {})),
                        outcome_status=outcome_status,
                        validation_errors=validation_errors,
                        processing_started_at=self.clock(),
                        processing_completed_at=self.clock(),
                    )
                )
        self.db.add_all([run, connection])
        try:
            self.db.commit()
            self.db.refresh(run)
        except Exception:
            self.db.rollback()
            raise
        return run

    @staticmethod
    def _safe_error_code(exc: Exception) -> str:
        if isinstance(exc, CatalogRetryDeferredError):
            return "partner_retry_deferred"
        if isinstance(exc, CatalogRecordRejected):
            return exc.code
        if isinstance(exc, CatalogTransactionCommitError):
            return "database_transaction_failed"
        classification = getattr(
            getattr(exc, "classification", None), "value",
            getattr(exc, "classification", None),
        )
        mapping = {
            "transient": "partner_transient_failure",
            "rate_limited": "partner_rate_limited",
            "authentication_failure": "partner_authentication_failure",
            "authorization_failure": "partner_authorization_failure",
            "malformed_response": "partner_malformed_response",
            "permanent_schema_error": "unsupported_partner_schema",
            "http_error": "partner_http_error",
        }
        if classification in mapping:
            return mapping[classification]
        if isinstance(exc, TimeoutError):
            return "catalog_sync_timeout"
        if isinstance(exc, ValueError):
            return "partner_configuration_or_payload_error"
        return "catalog_sync_failed"

    @staticmethod
    def _safe_error_message(exc: Exception) -> str:
        if isinstance(exc, CatalogRetryDeferredError):
            return str(exc)
        if isinstance(exc, CatalogRecordRejected):
            return exc.message
        if isinstance(exc, CatalogTransactionCommitError):
            return "Catalog database transaction failed; product and outbox changes were rolled back."
        classification = getattr(
            getattr(exc, "classification", None), "value",
            getattr(exc, "classification", None),
        )
        safe_messages = {
            "transient": "Partner connection or request timed out after bounded retries.",
            "rate_limited": "Partner rate limit persisted after bounded retries.",
            "authentication_failure": "Partner credentials were rejected.",
            "authorization_failure": "Partner denied access to the catalog.",
            "malformed_response": "Partner response was not valid bounded JSON.",
            "permanent_schema_error": "Partner schema version is not supported.",
            "http_error": "Partner returned a non-retryable HTTP status.",
        }
        return safe_messages.get(
            classification,
            "Catalog synchronization failed; inspect the run error code and server logs.",
        )

    def _ingest_snapshot(
        self,
        *,
        run: CatalogIngestionRun,
        connection: CatalogConnection,
        snapshot: Any,
        raw_payload: Any,
        retry_count: int,
        replay_of_run_id: uuid.UUID | None,
        lease_token: uuid.UUID | None = None,
    ) -> CatalogIngestionRun:
        expected_token = lease_token or run.lease_token
        if expected_token is None:
            raise CatalogRunLeaseLostError("Catalog run has no fencing token.")
        owned_run = self.db.execute(
            select(CatalogIngestionRun)
            .where(
                CatalogIngestionRun.id == run.id,
                CatalogIngestionRun.status == "processing",
                CatalogIngestionRun.lease_token == expected_token,
                CatalogIngestionRun.lease_expires_at > func.now(),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if owned_run is None:
            raise CatalogRunLeaseLostError(
                "Catalog run lease expired or was fenced before persistence began."
            )
        run = owned_run
        run.raw_catalog_snapshot = _json_value(raw_payload)
        run.payload_hash = _payload_hash(raw_payload)
        run.partner_schema_version = snapshot.schema_version
        run.received_record_count = len(snapshot.records)
        run.successful_record_count = 0
        run.rejected_record_count = 0
        run.skipped_record_count = 0
        run.failed_record_count = 0
        run.replay_of_run_id = replay_of_run_id

        records = list(snapshot.records)
        conflicting_product_ids: set[str] = set()
        seen_canonical_products: dict[str, str] = {}
        for candidate in records:
            candidate_id = (
                candidate.product.external_product_id
                if candidate.product is not None
                else external_product_id(candidate)
            )
            if candidate_id is None:
                continue
            candidate_errors = record_errors(candidate)
            if any(
                error.get("code") == "conflicting_duplicate_product"
                for error in candidate_errors
            ):
                conflicting_product_ids.add(candidate_id)
                continue
            if candidate.product is not None:
                fingerprint = _canonical_json(candidate.product)
                previous = seen_canonical_products.get(candidate_id)
                if previous is not None and previous != fingerprint:
                    conflicting_product_ids.add(candidate_id)
                else:
                    seen_canonical_products[candidate_id] = fingerprint

        for record in records:
            product = record.product
            product_id = (
                product.external_product_id if product is not None else external_product_id(record)
            )
            errors = record_errors(record)
            if product_id is not None and product_id in conflicting_product_ids:
                run.rejected_record_count += 1
                conflict_errors = [
                    {
                        "code": "conflicting_duplicate_product",
                        "message": "Multiple source records use this product identifier with conflicting content; none was selected.",
                        "field": "external_product_id",
                    }
                ]
                self._add_audit_record(
                    run_id=run.id,
                    record_index=record.record_index,
                    external_product_id=product_id,
                    raw_record=record.raw_payload,
                    outcome_status="rejected",
                    validation_errors=conflict_errors,
                )
                continue
            if errors:
                codes = {error.get("code") for error in errors}
                if codes == {"duplicate_identical_product"}:
                    outcome = "skipped"
                    run.skipped_record_count += 1
                else:
                    outcome = "rejected"
                    run.rejected_record_count += 1
                self._add_audit_record(
                    run_id=run.id,
                    record_index=record.record_index,
                    external_product_id=product_id,
                    raw_record=record.raw_payload,
                    outcome_status=outcome,
                    validation_errors=errors,
                )
                continue

            if product is None:
                run.rejected_record_count += 1
                self._add_audit_record(
                    run_id=run.id,
                    record_index=record.record_index,
                    external_product_id=product_id,
                    raw_record=record.raw_payload,
                    outcome_status="rejected",
                    validation_errors=[{
                        "code": "missing_canonical_product",
                        "message": "Adapter record contains no canonical product.",
                    }],
                )
                continue

            started_at = self.clock()
            try:
                try:
                    with self.db.begin_nested():
                        outcome = self._upsert_product(
                            integration_id=run.integration_id,
                            store_id=connection.store_id,
                            product=product,
                            catalog_timestamp=snapshot.catalog_updated_at,
                        )
                        audit_errors: list[dict[str, Any]] = []
                        self.db.add(
                            CatalogIngestionRecord(
                                run_id=run.id,
                                record_index=record.record_index,
                                external_product_id=product.external_product_id,
                                raw_record=_json_value(record.raw_payload),
                                outcome_status=outcome,
                                validation_errors=audit_errors,
                                processing_started_at=started_at,
                                processing_completed_at=self.clock(),
                            )
                        )
                        self.db.flush()
                except IntegrityError:
                    # A concurrent first insert may have won the unique key.
                    # Re-read that committed row under lock and re-apply the
                    # timestamp comparison rather than report a false success.
                    with self.db.begin_nested():
                        existing = self.repo.get_product_for_update(
                            run.integration_id, product.external_product_id
                        )
                        if existing is None:
                            raise
                        outcome = self._upsert_existing_product(
                            existing=existing,
                            store_id=connection.store_id,
                            product=product,
                            catalog_timestamp=snapshot.catalog_updated_at,
                        )
                        self.db.add(
                            CatalogIngestionRecord(
                                run_id=run.id,
                                record_index=record.record_index,
                                external_product_id=product.external_product_id,
                                raw_record=_json_value(record.raw_payload),
                                outcome_status=outcome,
                                validation_errors=[],
                                processing_started_at=started_at,
                                processing_completed_at=self.clock(),
                            )
                        )
                        self.db.flush()
                if outcome in SUCCESSFUL_OUTCOMES:
                    run.successful_record_count += 1
                else:
                    run.skipped_record_count += 1
            except CatalogRecordRejected as exc:
                run.rejected_record_count += 1
                self._add_audit_record(
                    run_id=run.id,
                    record_index=record.record_index,
                    external_product_id=product_id,
                    raw_record=record.raw_payload,
                    outcome_status="rejected",
                    validation_errors=[exc.as_dict()],
                    processing_started_at=started_at,
                )
            except SQLAlchemyError:
                logger.exception(
                    "catalog record persistence failed",
                    extra={"extra_fields": {"integration_id": str(run.integration_id), "record_index": record.record_index}},
                )
                run.failed_record_count += 1
                self._add_audit_record(
                    run_id=run.id,
                    record_index=record.record_index,
                    external_product_id=product_id,
                    raw_record=record.raw_payload,
                    outcome_status="failed",
                    validation_errors=[{
                        "code": "database_write_failed",
                        "message": "Database rejected this record; no successful outcome was recorded.",
                    }],
                    processing_started_at=started_at,
                )

        if run.failed_record_count > 0 or run.rejected_record_count > 0:
            run.status = "completed_with_errors"
        else:
            run.status = "completed"
        run.completed_at = self.clock()
        run.lease_token = None
        run.lease_expires_at = None
        run.error_info = {
            **(run.error_info or {}),
            "retry_count": retry_count,
        }
        connection.last_sync_at = run.completed_at
        if run.successful_record_count > 0:
            connection.last_successful_sync_at = run.completed_at
        self.db.add_all([run, connection])

        if run.successful_record_count > 0:
            self._create_completion_outbox(run)

        try:
            self.db.commit()
        except Exception as exc:
            self.db.rollback()
            raise CatalogTransactionCommitError(
                "Catalog product, audit and outbox transaction could not be committed."
            ) from exc
        self.db.refresh(run)
        return run

    def _add_audit_record(
        self,
        *,
        run_id: uuid.UUID,
        record_index: int,
        external_product_id: str | None,
        raw_record: Any,
        outcome_status: str,
        validation_errors: list[dict[str, Any]],
        processing_started_at: datetime | None = None,
    ) -> None:
        self.db.add(
            CatalogIngestionRecord(
                run_id=run_id,
                record_index=record_index,
                external_product_id=external_product_id,
                raw_record=_json_value(raw_record),
                outcome_status=outcome_status,
                validation_errors=validation_errors,
                processing_started_at=processing_started_at,
                processing_completed_at=self.clock(),
            )
        )

    def _upsert_product(
        self,
        *,
        integration_id: uuid.UUID,
        store_id: uuid.UUID,
        product: Any,
        catalog_timestamp: datetime | None,
    ) -> str:
        existing = self.repo.get_product_for_update(
            integration_id, product.external_product_id
        )
        effective_timestamp = validate_product(
            product,
            is_new=existing is None,
            catalog_timestamp=catalog_timestamp,
        )
        if existing is None:
            state = self._build_state(product, None, effective_timestamp)
            state["store_id"] = str(store_id)
            return self._insert_product(integration_id, store_id, state)
        return self._upsert_existing_product(
            existing=existing,
            store_id=store_id,
            product=product,
            catalog_timestamp=catalog_timestamp,
            validated_timestamp=effective_timestamp,
        )

    def _upsert_existing_product(
        self,
        *,
        existing: CatalogProduct,
        store_id: uuid.UUID,
        product: Any,
        catalog_timestamp: datetime | None,
        validated_timestamp: datetime | None = None,
    ) -> str:
        effective_timestamp = validated_timestamp or effective_source_timestamp(
            product, catalog_timestamp
        )
        desired = self._build_state(product, existing, effective_timestamp)
        desired["store_id"] = str(store_id)
        current_timestamp = existing.source_updated_at
        if current_timestamp is not None:
            current_timestamp = current_timestamp.astimezone(timezone.utc)
            if effective_timestamp < current_timestamp:
                return "stale"
            if effective_timestamp == current_timestamp:
                current_state = self._persisted_state(existing)
                if desired == current_state:
                    return "unchanged"
                raise CatalogRecordRejected(
                    "source_version_conflict",
                    "Product update has the same source timestamp but conflicts with the stored state.",
                    "source_updated_at",
                )

        self._apply_state(existing, desired, store_id)
        existing.last_ingested_at = self.clock()
        existing.content_hash = self._hash_state(desired)
        self.db.add(existing)
        self.db.flush()
        return "updated"

    def _insert_product(
        self,
        integration_id: uuid.UUID,
        store_id: uuid.UUID,
        state: dict[str, Any],
    ) -> str:
        category = self._resolve_category(
            integration_id,
            state["external_category_id"],
            state["category_name"],
            None,
        )
        product = CatalogProduct(
            integration_id=integration_id,
            store_id=store_id,
            external_product_id=state["external_product_id"],
            name=state["name"],
            description=state["description"],
            price_amount=state["price_amount"],
            currency_code=state["currency_code"],
            availability_status=state["availability_status"],
            category=category,
            source_updated_at=state["source_updated_at"],
            content_hash=self._hash_state(state),
            last_ingested_at=self.clock(),
        )
        product.variants = [
            ProductVariant(
                external_variant_id=item["external_variant_id"],
                name=item["name"],
                sku=item["sku"],
                price_override=item["price_override"],
                is_available=item["is_available"],
                source_updated_at=item["source_updated_at"],
            )
            for item in state["variants"]
        ]
        product.modifier_groups = [
            ModifierGroup(
                external_group_id=group["external_group_id"],
                name=group["name"],
                minimum_selections=group["minimum_selections"],
                maximum_selections=group["maximum_selections"],
                is_required=group["is_required"],
                options=[
                    ModifierOption(
                        external_option_id=option["external_option_id"],
                        name=option["name"],
                        price_adjustment=option["price_adjustment"],
                        is_available=option["is_available"],
                    )
                    for option in group["options"]
                ],
            )
            for group in state["modifier_groups"]
        ]
        self.db.add(product)
        self.db.flush()
        return "created"

    def _build_state(
        self,
        incoming: Any,
        existing: CatalogProduct | None,
        effective_timestamp: datetime,
    ) -> dict[str, Any]:
        if existing is None:
            state: dict[str, Any] = {
                "external_product_id": incoming.external_product_id,
                "name": incoming.product_name,
                "description": None,
                "price_amount": None,
                "currency_code": None,
                "availability_status": None,
                "external_category_id": None,
                "category_name": None,
                "source_updated_at": effective_timestamp,
                "variants": [],
                "modifier_groups": [],
            }
        else:
            current = self._persisted_state(existing)
            state = current.copy()
            state["variants"] = [item.copy() for item in current["variants"]]
            state["modifier_groups"] = [
                {**group, "options": [option.copy() for option in group["options"]]}
                for group in current["modifier_groups"]
            ]
            state["source_updated_at"] = effective_timestamp

        present = set(incoming.present_fields)
        mapping = {
            "product_name": "name",
            "description": "description",
            "price_amount": "price_amount",
            "currency_code": "currency_code",
            "availability_status": "availability_status",
        }
        for source_field, target_field in mapping.items():
            if source_field in present:
                value = getattr(incoming, source_field)
                if source_field == "price_amount":
                    value = decimal_amount(value)
                elif source_field == "currency_code" and value is not None:
                    value = value.strip().upper()
                elif source_field == "product_name" and value is not None:
                    value = value.strip()
                state[target_field] = value

        if "external_category_id" in present:
            previous_category_id = state["external_category_id"]
            state["external_category_id"] = incoming.external_category_id
            if incoming.external_category_id is None:
                state["category_name"] = None
            elif "category_name" in present:
                state["category_name"] = incoming.category_name or incoming.external_category_id
            elif existing is None or incoming.external_category_id != previous_category_id:
                # A new partner category must not inherit the previous category's label.
                state["category_name"] = incoming.external_category_id
        elif "category_name" in present and state["external_category_id"] is not None:
            state["category_name"] = incoming.category_name

        if "variants" in present:
            state["variants"] = self._variant_state(incoming.variants or [], existing, effective_timestamp)
        if "modifier_groups" in present:
            state["modifier_groups"] = self._modifier_state(incoming.modifier_groups or [], existing)
        return state

    def _persisted_state(self, product: CatalogProduct) -> dict[str, Any]:
        category = product.category
        return {
            "external_product_id": product.external_product_id,
            "store_id": str(product.store_id),
            "name": product.name,
            "description": product.description,
            "price_amount": decimal_amount(product.price_amount),
            "currency_code": product.currency_code,
            "availability_status": product.availability_status,
            "external_category_id": category.external_category_id if category else None,
            "category_name": category.name if category else None,
            "source_updated_at": (
                product.source_updated_at.astimezone(timezone.utc)
                if product.source_updated_at is not None
                else None
            ),
            "variants": sorted(
                [
                    {
                        "external_variant_id": variant.external_variant_id,
                        "name": variant.name,
                        "sku": variant.sku,
                        "price_override": decimal_amount(variant.price_override) if variant.price_override is not None else None,
                        "is_available": variant.is_available,
                        "source_updated_at": (
                            variant.source_updated_at.astimezone(timezone.utc)
                            if variant.source_updated_at is not None
                            else None
                        ),
                    }
                    for variant in product.variants
                ],
                key=lambda item: item["external_variant_id"],
            ),
            "modifier_groups": sorted(
                [
                    {
                        "external_group_id": group.external_group_id,
                        "name": group.name,
                        "minimum_selections": group.minimum_selections,
                        "maximum_selections": group.maximum_selections,
                        "is_required": group.is_required,
                        "options": sorted(
                            [
                                {
                                    "external_option_id": option.external_option_id,
                                    "name": option.name,
                                    "price_adjustment": decimal_amount(
                                        option.price_adjustment, allow_negative=True
                                    ),
                                    "is_available": option.is_available,
                                }
                                for option in group.options
                            ],
                            key=lambda item: item["external_option_id"],
                        ),
                    }
                    for group in product.modifier_groups
                ],
                key=lambda item: item["external_group_id"],
            ),
        }

    def _variant_state(
        self,
        variants: list[Any],
        existing: CatalogProduct | None,
        effective_timestamp: datetime,
    ) -> list[dict[str, Any]]:
        old = {
            item.external_variant_id: item
            for item in (existing.variants if existing is not None else [])
        }
        output: list[dict[str, Any]] = []
        seen: set[str] = set()
        availability_nullable = ProductVariant.__table__.c.is_available.nullable
        for item in variants:
            external_id = item.external_variant_id
            if external_id in seen:
                raise CatalogRecordRejected(
                    "duplicate_variant_identifier",
                    "Variant identifiers must be unique within a product.",
                    "variants",
                )
            seen.add(external_id)
            old_variant = old.get(external_id)

            availability_supplied = "availability" in item.model_fields_set
            available = item.availability
            if available is None:
                if availability_supplied and not availability_nullable:
                    raise CatalogRecordRejected(
                        "unknown_variant_availability",
                        "The database cannot store an explicit unknown variant availability.",
                        "variants",
                    )
                if not availability_supplied and old_variant is not None:
                    available = old_variant.is_available
                elif not availability_nullable:
                    raise CatalogRecordRejected(
                        "unknown_variant_availability",
                        "The database cannot store unknown availability for a new variant.",
                        "variants",
                    )

            if "sku" in item.model_fields_set:
                sku = item.sku
            else:
                sku = old_variant.sku if old_variant is not None else None

            if "price_override" in item.model_fields_set:
                price_override = (
                    decimal_amount(item.price_override)
                    if item.price_override is not None
                    else None
                )
            else:
                price_override = (
                    old_variant.price_override if old_variant is not None else None
                )

            output.append({
                "external_variant_id": external_id,
                "name": item.name,
                "sku": sku,
                "price_override": price_override,
                "is_available": available,
                "source_updated_at": effective_timestamp,
            })
        return sorted(output, key=lambda item: item["external_variant_id"])

    def _modifier_state(
        self, groups: list[Any], existing: CatalogProduct | None
    ) -> list[dict[str, Any]]:
        old_groups = {
            group.external_group_id: group
            for group in (
                existing.modifier_groups if existing is not None else []
            )
        }
        output: list[dict[str, Any]] = []
        seen_groups: set[str] = set()
        availability_nullable = ModifierOption.__table__.c.is_available.nullable

        for group in groups:
            group_id = group.external_group_id
            if group_id in seen_groups:
                raise CatalogRecordRejected(
                    "duplicate_modifier_group_identifier",
                    "Modifier group identifiers must be unique within a product.",
                    "modifier_groups",
                )
            seen_groups.add(group_id)
            old_group = old_groups.get(group_id)

            minimum = (
                group.minimum_selections
                if "minimum_selections" in group.model_fields_set or old_group is None
                else old_group.minimum_selections
            )
            maximum = (
                group.maximum_selections
                if "maximum_selections" in group.model_fields_set or old_group is None
                else old_group.maximum_selections
            )
            is_required = (
                group.is_required
                if "is_required" in group.model_fields_set or old_group is None
                else old_group.is_required
            )

            if "options" not in group.model_fields_set and old_group is not None:
                # The group was supplied, but its nested options collection was
                # omitted. Preserve the existing option rows and their values.
                options = [
                    {
                        "external_option_id": option.external_option_id,
                        "name": option.name,
                        "price_adjustment": option.price_adjustment,
                        "is_available": option.is_available,
                    }
                    for option in old_group.options
                ]
            else:
                old_options = {
                    option.external_option_id: option
                    for option in (
                        old_group.options if old_group is not None else []
                    )
                }
                options: list[dict[str, Any]] = []
                seen_options: set[str] = set()
                for option in group.options:
                    option_id = option.external_option_id
                    if option_id in seen_options:
                        raise CatalogRecordRejected(
                            "duplicate_modifier_option_identifier",
                            "Modifier option identifiers must be unique within a group.",
                            "modifier_groups",
                        )
                    seen_options.add(option_id)
                    old_option = old_options.get(option_id)

                    availability_supplied = "availability" in option.model_fields_set
                    available = option.availability
                    if available is None:
                        if availability_supplied and not availability_nullable:
                            raise CatalogRecordRejected(
                                "unknown_modifier_availability",
                                "The database cannot store an explicit unknown modifier availability.",
                                "modifier_groups",
                            )
                        if not availability_supplied and old_option is not None:
                            available = old_option.is_available
                        elif not availability_nullable:
                            raise CatalogRecordRejected(
                                "unknown_modifier_availability",
                                "The database cannot store unknown availability for a new modifier option.",
                                "modifier_groups",
                            )

                    if "price_adjustment" in option.model_fields_set:
                        price_adjustment = decimal_amount(
                            option.price_adjustment,
                            allow_negative=True,
                        )
                    else:
                        price_adjustment = (
                            old_option.price_adjustment
                            if old_option is not None
                            else Decimal("0.00")
                        )

                    options.append({
                        "external_option_id": option_id,
                        "name": option.name,
                        "price_adjustment": price_adjustment,
                        "is_available": available,
                    })

            output.append({
                "external_group_id": group_id,
                "name": group.name,
                "minimum_selections": minimum,
                "maximum_selections": maximum,
                "is_required": is_required,
                "options": sorted(
                    options,
                    key=lambda item: item["external_option_id"],
                ),
            })
        return sorted(output, key=lambda item: item["external_group_id"])

    def _apply_state(
        self, existing: CatalogProduct, state: dict[str, Any], store_id: uuid.UUID
    ) -> None:
        existing.store_id = store_id
        existing.name = state["name"]
        existing.description = state["description"]
        existing.price_amount = state["price_amount"]
        existing.currency_code = state["currency_code"]
        existing.availability_status = state["availability_status"]
        existing.source_updated_at = state["source_updated_at"]
        existing.category = self._resolve_category(
            existing.integration_id,
            state["external_category_id"],
            state["category_name"],
            existing.category,
        )

        if "variants" in state:
            self._replace_variants(existing, state["variants"])
        if "modifier_groups" in state:
            self._replace_modifier_groups(existing, state["modifier_groups"])

    def _resolve_category(
        self,
        integration_id: uuid.UUID,
        external_category_id: str | None,
        category_name: str | None,
        current: CatalogCategory | None,
    ) -> CatalogCategory | None:
        if external_category_id is None:
            return None
        category = self.repo.get_category(integration_id, external_category_id)
        if category is None:
            try:
                with self.db.begin_nested():
                    category = CatalogCategory(
                        integration_id=integration_id,
                        external_category_id=external_category_id,
                        name=(category_name or external_category_id)[:255],
                        canonical_category_key=None,
                        is_mapped=False,
                    )
                    self.db.add(category)
                    self.db.flush()
            except IntegrityError:
                category = self.repo.get_category(integration_id, external_category_id)
                if category is None:
                    raise
        elif category_name and category.name != category_name:
            category.name = category_name[:255]
            self.db.add(category)
        return category

    def _replace_variants(
        self, product: CatalogProduct, values: list[dict[str, Any]]
    ) -> None:
        existing = {item.external_variant_id: item for item in product.variants}
        desired_ids = {item["external_variant_id"] for item in values}
        for external_id, row in existing.items():
            if external_id not in desired_ids:
                product.variants.remove(row)
                self.db.delete(row)
        for value in values:
            row = existing.get(value["external_variant_id"])
            if row is None:
                row = ProductVariant(
                    external_variant_id=value["external_variant_id"],
                )
                # Keep an already-loaded relationship collection coherent in
                # this Session as well as persisting the foreign-key row.
                product.variants.append(row)
            row.name = value["name"]
            row.sku = value["sku"]
            row.price_override = value["price_override"]
            row.is_available = value["is_available"]
            row.source_updated_at = value["source_updated_at"]

    def _replace_modifier_groups(
        self, product: CatalogProduct, values: list[dict[str, Any]]
    ) -> None:
        existing = {item.external_group_id: item for item in product.modifier_groups}
        desired_ids = {item["external_group_id"] for item in values}
        for external_id, row in existing.items():
            if external_id not in desired_ids:
                product.modifier_groups.remove(row)
                self.db.delete(row)
        for value in values:
            row = existing.get(value["external_group_id"])
            if row is None:
                row = ModifierGroup(
                    external_group_id=value["external_group_id"],
                )
                # Back-populate the ORM collection so later updates in this
                # Session see the group without requiring an explicit refresh.
                product.modifier_groups.append(row)
            row.name = value["name"]
            row.minimum_selections = value["minimum_selections"]
            row.maximum_selections = value["maximum_selections"]
            row.is_required = value["is_required"]
            self._replace_modifier_options(row, value["options"])

    def _replace_modifier_options(
        self, group: ModifierGroup, values: list[dict[str, Any]]
    ) -> None:
        existing = {item.external_option_id: item for item in group.options}
        desired_ids = {item["external_option_id"] for item in values}
        for external_id, row in existing.items():
            if external_id not in desired_ids:
                group.options.remove(row)
                self.db.delete(row)
        for value in values:
            row = existing.get(value["external_option_id"])
            if row is None:
                row = ModifierOption(
                    external_option_id=value["external_option_id"],
                )
                # Maintain the loaded child collection after an empty -> filled
                # transition in the same SQLAlchemy Session.
                group.options.append(row)
            row.name = value["name"]
            row.price_adjustment = value["price_adjustment"]
            row.is_available = value["is_available"]

    @staticmethod
    def _hash_state(state: dict[str, Any]) -> str:
        return hashlib.sha256(_canonical_json(state).encode("utf-8")).hexdigest()

    def _create_completion_outbox(self, run: CatalogIngestionRun) -> None:
        payload = {
            "event": EVENT_CATALOG_SYNC_COMPLETED,
            "integration_id": str(run.integration_id),
            "run_id": str(run.id),
            "status": run.status,
            "received_record_count": run.received_record_count,
            "successful_record_count": run.successful_record_count,
            "rejected_record_count": run.rejected_record_count,
            "skipped_record_count": run.skipped_record_count,
            "failed_record_count": run.failed_record_count,
            "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        }
        webhooks = WebhookRepository(self.db).list_active_for_event(
            run.integration_id, EVENT_CATALOG_SYNC_COMPLETED
        )
        if not webhooks:
            return
        event_id = uuid.uuid4()
        body = serialize_payload(payload)
        delivery_repo = WebhookDeliveryRepository(self.db)
        for webhook in webhooks:
            delivery_repo.create_or_get_idempotent(
                webhook_id=webhook.id,
                event_type=EVENT_CATALOG_SYNC_COMPLETED,
                payload=payload,
                idempotency_key=f"catalog-run:{run.id}",
                event_id=event_id,
                payload_body=body,
                payload_format_version=PAYLOAD_FORMAT_VERSION,
            )

    def replay(
        self,
        *,
        integration_id: uuid.UUID,
        owner_id: uuid.UUID,
        run_id: uuid.UUID,
    ) -> tuple[CatalogIngestionRun, bool]:
        integration, connection = self.get_connection(
            integration_id=integration_id, owner_id=owner_id, for_update=True
        )
        if connection is None or not connection.is_enabled:
            raise ValidationAppError("An enabled catalog connection is required to replay a run.")
        original = self.repo.get_run(integration_id, run_id, include_records=True)
        if original is None:
            raise NotFoundError(f"Catalog ingestion run '{run_id}' was not found.")
        if original.status not in {"failed", "completed_with_errors", "completed"}:
            raise ConflictError("Only completed or failed runs can be replayed.")
        # Retry-After protects a future partner request only. A stored
        # snapshot can be replayed locally without contacting the partner.
        snapshot_json = original.raw_catalog_snapshot
        requires_partner_fetch = not isinstance(snapshot_json, dict) or not snapshot_json
        retry_not_before_value = (original.error_info or {}).get("retry_not_before")
        if requires_partner_fetch and isinstance(retry_not_before_value, str):
            try:
                retry_not_before = datetime.fromisoformat(
                    retry_not_before_value.replace("Z", "+00:00")
                )
                if retry_not_before.tzinfo is None:
                    retry_not_before = retry_not_before.replace(tzinfo=timezone.utc)
            except ValueError as exc:
                raise ConflictError(
                    "The original run contains invalid partner retry deferral metadata; replay is blocked."
                ) from exc
            now = self.clock()
            if now.tzinfo is None:
                now = now.replace(tzinfo=timezone.utc)
            if now.astimezone(timezone.utc) < retry_not_before.astimezone(timezone.utc):
                raise ConflictError(
                    "Partner requested that this run not be replayed before "
                    f"{retry_not_before.astimezone(timezone.utc).isoformat()}."
                )
        adapter = self._get_adapter(connection.partner_type)
        request_key = f"replay-{original.id}"
        merchant = self.db.get(Merchant, connection.merchant_id)
        store = self.db.get(Store, connection.store_id)
        if merchant is None or store is None:
            raise ValidationAppError("Catalog connection merchant/store no longer exists.")
        identity = self._request_identity(
            integration, connection, merchant.external_merchant_id, store.external_store_id
        )
        replay_run, created = self.repo.reserve_run(
            integration_id=integration_id,
            idempotency_key=request_key,
            partner_schema_version=connection.partner_schema_version,
            request_identity=identity,
            partner_type=connection.partner_type,
            lease_ttl_seconds=int(settings.CATALOG_SYNC_LEASE_TTL_SECONDS),
            replay_of_run_id=original.id,
        )
        if not created:
            return replay_run, True

        lease_token = replay_run.lease_token
        if lease_token is None:
            raise CatalogRunLeaseLostError("New replay reservation did not include a lease token.")
        heartbeat = CatalogRunLeaseHeartbeat(
            run_id=replay_run.id,
            lease_token=lease_token,
            lease_ttl_seconds=int(settings.CATALOG_SYNC_LEASE_TTL_SECONDS),
        )
        with heartbeat:
            if not isinstance(snapshot_json, dict) or not snapshot_json:
                # Transport failures have no source snapshot; replay through the
                # configured current partner endpoint using the new replay key.
                retry_count = 0
                snapshot: Any | None = None
                try:
                    raw_payload, retry_count = self._fetch_with_retries(connection.partner_type)
                    snapshot = adapter.normalize(raw_payload)
                    self._validate_snapshot_identity(
                        snapshot=snapshot,
                        adapter_partner_type=getattr(adapter, "partner_type", None),
                        connection=connection,
                        merchant_external_id=merchant.external_merchant_id,
                        store_external_id=store.external_store_id,
                    )
                    return self._ingest_snapshot(
                        run=replay_run,
                        connection=connection,
                        snapshot=snapshot,
                        raw_payload=raw_payload,
                        retry_count=retry_count,
                        replay_of_run_id=original.id,
                        lease_token=lease_token,
                    ), False
                except Exception as exc:
                    retry_count = max(
                        retry_count,
                        int(getattr(exc, "catalog_retry_count", 0)),
                    )
                    replay_run = self._finalize_failed_run(
                        run=replay_run,
                        connection=connection,
                        retry_count=retry_count,
                        lease_token=lease_token,
                        error_code=self._safe_error_code(exc),
                        message=self._safe_error_message(exc),
                        received_record_count=(
                            len(snapshot.records)
                            if "snapshot" in locals() and snapshot is not None
                            else 0
                        ),
                        transaction_failure=isinstance(exc, CatalogTransactionCommitError),
                        source_records=list(snapshot.records) if snapshot is not None else [],
                        record_error=exc.as_dict() if isinstance(exc, CatalogRecordRejected) else None,
                        retry_not_before=getattr(exc, "retry_not_before", None),
                    retry_after_seconds=getattr(exc, "retry_after_seconds", None),
                    )
                    return replay_run, False

            try:
                snapshot = adapter.normalize(snapshot_json)
                self._validate_snapshot_identity(
                    snapshot=snapshot,
                    adapter_partner_type=getattr(adapter, "partner_type", None),
                    connection=connection,
                    merchant_external_id=merchant.external_merchant_id,
                    store_external_id=store.external_store_id,
                )
                return self._ingest_snapshot(
                    run=replay_run,
                    connection=connection,
                    snapshot=snapshot,
                    raw_payload=snapshot_json,
                    retry_count=0,
                    replay_of_run_id=original.id,
                    lease_token=lease_token,
                ), False
            except Exception as exc:
                replay_run = self._finalize_failed_run(
                    run=replay_run,
                    connection=connection,
                    retry_count=0,
                    lease_token=lease_token,
                    error_code=self._safe_error_code(exc),
                    message=self._safe_error_message(exc),
                    raw_payload=snapshot_json,
                    received_record_count=(
                        len(snapshot.records)
                        if "snapshot" in locals() and snapshot is not None
                        else 0
                    ),
                    transaction_failure=isinstance(exc, CatalogTransactionCommitError),
                    source_records=list(snapshot.records) if "snapshot" in locals() and snapshot is not None else [],
                    record_error=exc.as_dict() if isinstance(exc, CatalogRecordRejected) else None,
                    retry_not_before=getattr(exc, "retry_not_before", None),
                        retry_after_seconds=getattr(exc, "retry_after_seconds", None),
                )
                return replay_run, False
