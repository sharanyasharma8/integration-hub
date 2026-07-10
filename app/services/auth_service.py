"""
Authentication business logic.

Routes call into this service; this service calls repositories. It
never touches SQLAlchemy directly and never knows about HTTP status
codes or FastAPI — it raises domain exceptions
(app/exceptions/custom_exceptions.py) and lets the exception handler
middleware translate those into HTTP responses.
"""

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.core.security import (
    TokenType,
    create_access_token,
    create_refresh_token_jwt,
    decode_token,
    generate_refresh_secret,
    hash_password,
    hash_token_value,
    verify_password,
)
from app.core.config import settings
from app.exceptions.custom_exceptions import (
    InvalidCredentialsError,
    InvalidTokenError,
    TokenExpiredError,
    UserAlreadyExistsError,
)
from app.models.user import User
from app.repositories.refresh_token_repository import RefreshTokenRepository
from app.repositories.user_repository import UserRepository
from app.schemas.auth import TokenResponse


class AuthService:
    def __init__(self, db: Session):
        self.db = db
        self.user_repo = UserRepository(db)
        self.refresh_repo = RefreshTokenRepository(db)

    def register(self, *, email: str, password: str, full_name: str) -> tuple[User, TokenResponse]:
        existing = self.user_repo.get_by_email(email)
        if existing is not None:
            raise UserAlreadyExistsError(f"A user with email '{email}' already exists.")

        user = self.user_repo.create(
            email=email,
            hashed_password=hash_password(password),
            full_name=full_name,
        )
        tokens = self._issue_tokens(user.id)
        return user, tokens

    def login(self, *, email: str, password: str) -> tuple[User, TokenResponse]:
        user = self.user_repo.get_by_email(email)
        if user is None or not verify_password(password, user.hashed_password):
            raise InvalidCredentialsError("Incorrect email or password.")
        if not user.is_active:
            raise InvalidCredentialsError("This account has been deactivated.")

        tokens = self._issue_tokens(user.id)
        return user, tokens

    def refresh(self, *, refresh_token: str) -> TokenResponse:
        payload = decode_token(refresh_token, expected_type=TokenType.REFRESH)
        jti = payload.get("jti")
        user_id = payload.get("sub")

        token_hash = hash_token_value(jti)
        stored_token = self.refresh_repo.get_by_hash(token_hash)

        if stored_token is None or stored_token.revoked:
            raise InvalidTokenError("Refresh token has been revoked or does not exist.")

        expires_at = stored_token.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at < datetime.now(timezone.utc):
            raise TokenExpiredError("Refresh token has expired.")

        # Rotate: revoke the presented token, issue a brand new pair.
        # This means a stolen-and-replayed refresh token is unusable
        # the moment the legitimate user refreshes once more.
        self.refresh_repo.revoke(stored_token)

        return self._issue_tokens(uuid.UUID(user_id))

    def logout(self, *, refresh_token: str) -> None:
        payload = decode_token(refresh_token, expected_type=TokenType.REFRESH)
        jti = payload.get("jti")
        token_hash = hash_token_value(jti)

        stored_token = self.refresh_repo.get_by_hash(token_hash)
        if stored_token is not None and not stored_token.revoked:
            self.refresh_repo.revoke(stored_token)

    def _issue_tokens(self, user_id: uuid.UUID) -> TokenResponse:
        access_token = create_access_token(subject=str(user_id))

        jti = generate_refresh_secret()
        refresh_jwt = create_refresh_token_jwt(subject=str(user_id), jti=jti)

        expires_at = datetime.now(timezone.utc) + timedelta(
            days=settings.REFRESH_TOKEN_EXPIRE_DAYS
        )
        self.refresh_repo.create(
            user_id=user_id, token_hash=hash_token_value(jti), expires_at=expires_at
        )

        return TokenResponse(access_token=access_token, refresh_token=refresh_jwt)
