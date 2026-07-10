"""
Integration management routes.

Every route requires an authenticated user (JWT) via get_current_user
and every service call is scoped to that user's id — a user can only
ever see or modify integrations they own.
"""

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.common import PaginatedResponse, PaginationMeta
from app.schemas.integration import (
    IntegrationCreateRequest,
    IntegrationResponse,
    IntegrationUpdateRequest,
)
from app.services.integration_service import IntegrationService

router = APIRouter(prefix="/integrations", tags=["Integrations"])


@router.post("", response_model=IntegrationResponse, status_code=status.HTTP_201_CREATED)
def create_integration(
    payload: IntegrationCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> IntegrationResponse:
    service = IntegrationService(db)
    integration = service.create(
        owner_id=current_user.id, name=payload.name, description=payload.description
    )
    return IntegrationResponse.model_validate(integration)


@router.get("", response_model=PaginatedResponse[IntegrationResponse])
def list_integrations(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaginatedResponse[IntegrationResponse]:
    service = IntegrationService(db)
    items, total = service.list_for_owner(
        owner_id=current_user.id, limit=limit, offset=offset
    )
    return PaginatedResponse[IntegrationResponse](
        items=[IntegrationResponse.model_validate(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.get("/{integration_id}", response_model=IntegrationResponse)
def get_integration(
    integration_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> IntegrationResponse:
    service = IntegrationService(db)
    return service.get(integration_id=integration_id, owner_id=current_user.id)


@router.patch("/{integration_id}", response_model=IntegrationResponse)
def update_integration(
    integration_id: uuid.UUID,
    payload: IntegrationUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> IntegrationResponse:
    service = IntegrationService(db)
    integration = service.update(
        integration_id=integration_id,
        owner_id=current_user.id,
        name=payload.name,
        description=payload.description,
    )
    return IntegrationResponse.model_validate(integration)


@router.post("/{integration_id}/enable", response_model=IntegrationResponse)
def enable_integration(
    integration_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> IntegrationResponse:
    service = IntegrationService(db)
    integration = service.set_enabled(
        integration_id=integration_id, owner_id=current_user.id, is_enabled=True
    )
    return IntegrationResponse.model_validate(integration)


@router.post("/{integration_id}/disable", response_model=IntegrationResponse)
def disable_integration(
    integration_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> IntegrationResponse:
    service = IntegrationService(db)
    integration = service.set_enabled(
        integration_id=integration_id, owner_id=current_user.id, is_enabled=False
    )
    return IntegrationResponse.model_validate(integration)


@router.delete("/{integration_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_integration(
    integration_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    service = IntegrationService(db)
    service.delete(integration_id=integration_id, owner_id=current_user.id)
