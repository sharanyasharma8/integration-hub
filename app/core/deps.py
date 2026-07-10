"""
Shared FastAPI dependencies.

Two distinct authentication mechanisms exist in this system, and this
module keeps them explicitly separate rather than letting them blur:

  - get_current_user: JWT-based, identifies a human User operating
    the platform (e.g. via a dashboard or direct API usage).
  - get_current_integration: API-key-based, identifies a machine
    caller acting as a specific Integration. Added in
    app/services/api_key_service.py's module (Module 5) once APIKey
    plumbing exists, and imported by any route that accepts
    machine-to-machine calls.

Conflating "who is logged in" with "which integration is this
request acting as" is a common design mistake this project avoids
on purpose.
"""

import uuid

from fastapi import Depends, Header
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import TokenType, decode_token
from app.exceptions.custom_exceptions import InvalidAPIKeyError, InvalidTokenError, UnauthorizedError
from app.models.integration import Integration
from app.models.user import User
from app.repositories.user_repository import UserRepository

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)


def get_current_user(
    token: str | None = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    """
    Resolve the authenticated User from a Bearer access token.
    Raises UnauthorizedError (-> 401) if the token is missing,
    invalid, expired, or no longer corresponds to an active user.
    """
    if token is None:
        raise UnauthorizedError("Missing bearer access token.")

    payload = decode_token(token, expected_type=TokenType.ACCESS)
    user_id = payload.get("sub")
    if user_id is None:
        raise InvalidTokenError("Access token is missing a subject claim.")

    user = UserRepository(db).get_by_id(uuid.UUID(user_id))
    if user is None or not user.is_active:
        raise UnauthorizedError("User no longer exists or is inactive.")

    return user


def get_current_integration(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    db: Session = Depends(get_db),
) -> Integration:
    """
    Resolve the calling Integration from an X-API-Key header. This is
    the machine-to-machine counterpart to get_current_user: it never
    knows about a human User at all, only which Integration a given
    secret is scoped to. Used by routes meant to be called by external
    systems acting on behalf of a specific integration (e.g. triggering
    a webhook event), as opposed to a human managing the dashboard.
    """
    # Imported locally to avoid a circular import between deps.py and
    # api_key_service.py at module load time.
    from app.services.api_key_service import APIKeyService

    if x_api_key is None:
        raise InvalidAPIKeyError("Missing X-API-Key header.")

    return APIKeyService(db).authenticate(raw_key=x_api_key)
