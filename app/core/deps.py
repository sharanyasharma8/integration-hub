"""JWT user and scoped API-key authentication dependencies."""
import uuid
from dataclasses import dataclass

from fastapi import Depends, Header
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import TokenType, decode_token
from app.exceptions.custom_exceptions import (
    ForbiddenError, InvalidAPIKeyError, InvalidTokenError, UnauthorizedError,
)
from app.models.integration import Integration
from app.models.user import User
from app.repositories.user_repository import UserRepository


oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)


@dataclass(frozen=True)
class AuthenticatedIntegration:
    """An authenticated machine principal and its explicitly granted scopes."""
    integration: Integration
    scopes: frozenset[str]

    def require_scope(self, scope: str) -> None:
        if scope not in self.scopes:
            raise ForbiddenError("API key does not have permission for this action.")


def get_current_user(
    token: str | None = Depends(oauth2_scheme), db: Session = Depends(get_db),
) -> User:
    if token is None:
        raise UnauthorizedError("Missing bearer access token.")
    payload = decode_token(token, expected_type=TokenType.ACCESS)
    try:
        user_id = uuid.UUID(payload["sub"])
    except (ValueError, TypeError, AttributeError) as exc:
        raise InvalidTokenError("Access token subject is invalid.") from exc
    user = UserRepository(db).get_by_id(user_id)
    if user is None or not user.is_active:
        raise UnauthorizedError("User no longer exists or is inactive.")
    return user


def get_current_integration(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    db: Session = Depends(get_db),
) -> AuthenticatedIntegration:
    from app.services.api_key_service import APIKeyService

    if x_api_key is None:
        raise InvalidAPIKeyError("Missing X-API-Key header.")
    api_key = APIKeyService(db).authenticate(raw_key=x_api_key)
    return AuthenticatedIntegration(
        integration=api_key.integration,
        scopes=frozenset(api_key.scopes),
    )
