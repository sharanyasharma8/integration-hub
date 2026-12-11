"""Authenticated catalog connection, ingestion, replay and query routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.rate_limit import rate_limit
from app.models.merchant import Merchant
from app.models.store import Store
from app.models.user import User
from app.schemas.catalog_ingestion import (
    CatalogConnectionRequest,
    CatalogConnectionResponse,
    CatalogHealthResponse,
    CatalogIngestionDetailResponse,
    CatalogIngestionRecordResponse,
    CatalogProductResponse,
    CatalogQuarantineItem,
    CatalogSyncResponse,
)
from app.schemas.common import PaginatedResponse, PaginationMeta
from app.services.catalog_ingestion_service import CatalogIngestionService

router = APIRouter(prefix="/integrations", tags=["Catalog"])


def _sync_response(run: object, *, reused: bool = False) -> CatalogSyncResponse:
    payload = {
        field: getattr(run, field)
        for field in (
            "id",
            "integration_id",
            "partner_schema_version",
            "status",
            "payload_hash",
            "started_at",
            "completed_at",
            "received_record_count",
            "successful_record_count",
            "rejected_record_count",
            "skipped_record_count",
            "failed_record_count",
            "replay_of_run_id",
        )
    }
    payload["error_info"] = {
        key: value
        for key, value in (run.error_info or {}).items()
        if key != "request_identity"
    }
    payload["reused"] = reused
    return CatalogSyncResponse.model_validate(payload)


def _product_response(product: object) -> CatalogProductResponse:
    return CatalogProductResponse(
        id=product.id,
        integration_id=product.integration_id,
        store_id=product.store_id,
        external_product_id=product.external_product_id,
        name=product.name,
        description=product.description,
        price_amount=product.price_amount,
        currency_code=product.currency_code,
        availability_status=product.availability_status,
        category_id=product.category_id,
        source_updated_at=product.source_updated_at,
        content_hash=product.content_hash,
        variants=[
            {
                "external_variant_id": item.external_variant_id,
                "name": item.name,
                "sku": item.sku,
                "price_override": item.price_override,
                "is_available": item.is_available,
                "source_updated_at": item.source_updated_at,
            }
            for item in product.variants
        ],
        modifier_groups=[
            {
                "external_group_id": group.external_group_id,
                "name": group.name,
                "minimum_selections": group.minimum_selections,
                "maximum_selections": group.maximum_selections,
                "is_required": group.is_required,
                "options": [
                    {
                        "external_option_id": option.external_option_id,
                        "name": option.name,
                        "price_adjustment": option.price_adjustment,
                        "is_available": option.is_available,
                    }
                    for option in group.options
                ],
            }
            for group in product.modifier_groups
        ],
    )


@router.put(
    "/{integration_id}/catalog-connection",
    response_model=CatalogConnectionResponse,
)
def configure_catalog_connection(
    integration_id: uuid.UUID,
    payload: CatalogConnectionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CatalogConnectionResponse:
    service = CatalogIngestionService(db)
    connection = service.configure_connection(
        integration_id=integration_id,
        owner_id=current_user.id,
        merchant_id=payload.merchant_id,
        store_id=payload.store_id,
        partner_type=payload.partner_type,
        is_enabled=payload.is_enabled,
    )
    merchant = db.get(Merchant, connection.merchant_id)
    store = db.get(Store, connection.store_id)
    response = CatalogConnectionResponse.model_validate(connection)
    return response.model_copy(
        update={
            "external_merchant_id": merchant.external_merchant_id if merchant else None,
            "external_store_id": store.external_store_id if store else None,
        }
    )


@router.post(
    "/{integration_id}/catalog/sync",
    response_model=CatalogSyncResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[
        Depends(
            rate_limit(
                "catalog:sync",
                settings.RATE_LIMIT_EVENT_PER_WINDOW,
            )
        )
    ],
)
def synchronize_catalog(
    integration_id: uuid.UUID,
    idempotency_key: str = Header(
        ..., alias="Idempotency-Key", min_length=1, max_length=255
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CatalogSyncResponse:
    run, reused = CatalogIngestionService(db).sync(
        integration_id=integration_id,
        owner_id=current_user.id,
        idempotency_key=idempotency_key,
    )
    return _sync_response(run, reused=reused)


@router.post(
    "/{integration_id}/catalog/ingestions/{run_id}/replay",
    response_model=CatalogSyncResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[
        Depends(
            rate_limit(
                "catalog:replay",
                settings.RATE_LIMIT_EVENT_PER_WINDOW,
            )
        )
    ],
)
def replay_catalog_ingestion(
    integration_id: uuid.UUID,
    run_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CatalogSyncResponse:
    run, reused = CatalogIngestionService(db).replay(
        integration_id=integration_id,
        owner_id=current_user.id,
        run_id=run_id,
    )
    return _sync_response(run, reused=reused)


@router.get(
    "/{integration_id}/catalog/products",
    response_model=PaginatedResponse[CatalogProductResponse],
)
def list_catalog_products(
    integration_id: uuid.UUID,
    store_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaginatedResponse[CatalogProductResponse]:
    service = CatalogIngestionService(db)
    service.get_connection(integration_id=integration_id, owner_id=current_user.id)
    items, total = service.repo.list_products(
        integration_id,
        store_id=store_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse[CatalogProductResponse](
        items=[_product_response(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.get(
    "/{integration_id}/catalog/ingestions",
    response_model=PaginatedResponse[CatalogSyncResponse],
)
def list_catalog_ingestions(
    integration_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaginatedResponse[CatalogSyncResponse]:
    service = CatalogIngestionService(db)
    service.get_connection(integration_id=integration_id, owner_id=current_user.id)
    items, total = service.repo.list_runs(integration_id, limit=limit, offset=offset)
    return PaginatedResponse[CatalogSyncResponse](
        items=[_sync_response(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.get(
    "/{integration_id}/catalog/ingestions/{run_id}",
    response_model=CatalogIngestionDetailResponse,
)
def get_catalog_ingestion(
    integration_id: uuid.UUID,
    run_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CatalogIngestionDetailResponse:
    service = CatalogIngestionService(db)
    service.get_connection(integration_id=integration_id, owner_id=current_user.id)
    run = service.repo.get_run(integration_id, run_id, include_records=True)
    if run is None:
        from app.exceptions.custom_exceptions import NotFoundError

        raise NotFoundError(f"Catalog ingestion run '{run_id}' was not found.")
    base = _sync_response(run).model_dump()
    return CatalogIngestionDetailResponse(
        **base,
        records=[
            CatalogIngestionRecordResponse.model_validate(record)
            for record in run.records
        ],
    )


@router.get(
    "/{integration_id}/catalog/quarantine",
    response_model=PaginatedResponse[CatalogQuarantineItem],
)
def list_catalog_quarantine(
    integration_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaginatedResponse[CatalogQuarantineItem]:
    service = CatalogIngestionService(db)
    service.get_connection(integration_id=integration_id, owner_id=current_user.id)
    items, total = service.repo.list_quarantine(
        integration_id,
        limit=limit,
        offset=offset,
    )
    responses = []
    for item in items:
        validation_errors = item.validation_errors or []
        responses.append(
            CatalogQuarantineItem(
                run_id=item.run_id,
                record_index=item.record_index,
                external_product_id=item.external_product_id,
                outcome_status=item.outcome_status,
                error_codes=[
                    str(error.get("code", "validation_error"))
                    for error in validation_errors
                    if isinstance(error, dict)
                ],
                validation_errors=validation_errors,
                processing_started_at=item.processing_started_at,
                processing_completed_at=item.processing_completed_at,
                created_at=item.created_at,
            )
        )
    return PaginatedResponse[CatalogQuarantineItem](
        items=responses,
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.get(
    "/{integration_id}/catalog/health",
    response_model=CatalogHealthResponse,
)
def get_catalog_health(
    integration_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CatalogHealthResponse:
    service = CatalogIngestionService(db)
    integration, connection = service.get_connection(
        integration_id=integration_id,
        owner_id=current_user.id,
    )
    counts = service.repo.health_counts(integration_id)
    last_run = service.repo.list_runs(integration_id, limit=1, offset=0)[0]
    return CatalogHealthResponse(
        integration_id=integration.id,
        configured=connection is not None,
        partner_type=connection.partner_type if connection else None,
        last_sync_at=connection.last_sync_at if connection else None,
        last_successful_sync_at=(
            connection.last_successful_sync_at if connection else None
        ),
        last_run_status=last_run[0].status if last_run else None,
        **counts,
    )
