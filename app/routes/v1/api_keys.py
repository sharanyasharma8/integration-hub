"""API key management with ownership checks and sensitive-operation throttling."""
import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.rate_limit import rate_limit
from app.models.user import User
from app.schemas.api_key import APIKeyCreatedResponse, APIKeyCreateRequest, APIKeyResponse
from app.services.api_key_service import APIKeyService

router = APIRouter(prefix="/integrations/{integration_id}/api-keys", tags=["API Keys"])
_key_limit = Depends(rate_limit("api-keys:write", settings.RATE_LIMIT_WEBHOOK_PER_WINDOW))


@router.post("", response_model=APIKeyCreatedResponse, status_code=status.HTTP_201_CREATED, dependencies=[_key_limit])
def create_api_key(
    integration_id: uuid.UUID, payload: APIKeyCreateRequest,
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
) -> APIKeyCreatedResponse:
    api_key, raw_key = APIKeyService(db).create(
        integration_id=integration_id, owner_id=current_user.id,
        name=payload.name, scopes=payload.scopes,
    )
    return APIKeyCreatedResponse(**APIKeyResponse.model_validate(api_key).model_dump(), raw_key=raw_key)


@router.get("", response_model=list[APIKeyResponse])
def list_api_keys(
    integration_id: uuid.UUID, current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[APIKeyResponse]:
    keys = APIKeyService(db).list_for_integration(integration_id=integration_id, owner_id=current_user.id)
    return [APIKeyResponse.model_validate(key) for key in keys]


@router.post("/{api_key_id}/rotate", response_model=APIKeyCreatedResponse, dependencies=[_key_limit])
def rotate_api_key(
    integration_id: uuid.UUID, api_key_id: uuid.UUID,
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
) -> APIKeyCreatedResponse:
    new_key, raw_key = APIKeyService(db).rotate(
        integration_id=integration_id, owner_id=current_user.id, api_key_id=api_key_id
    )
    return APIKeyCreatedResponse(**APIKeyResponse.model_validate(new_key).model_dump(), raw_key=raw_key)


@router.delete("/{api_key_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[_key_limit])
def delete_api_key(
    integration_id: uuid.UUID, api_key_id: uuid.UUID,
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
) -> None:
    APIKeyService(db).delete(integration_id=integration_id, owner_id=current_user.id, api_key_id=api_key_id)
