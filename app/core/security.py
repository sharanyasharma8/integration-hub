"""Centralized password, JWT, refresh-token and API-key cryptographic operations."""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any

import jwt
from passlib.context import CryptContext

from app.core.config import settings
from app.exceptions.custom_exceptions import InvalidTokenError, TokenExpiredError

_pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


class TokenType(str, Enum):
    ACCESS = "access"
    REFRESH = "refresh"


def hash_password(plain_password: str) -> str:
    return _pwd_context.hash(plain_password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return _pwd_context.verify(plain_password, hashed_password)


def create_access_token(subject: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {"sub": subject, "type": TokenType.ACCESS.value, "exp": expire}
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token_jwt(subject: str, jti: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    payload = {"sub": subject, "type": TokenType.REFRESH.value, "jti": jti, "exp": expire}
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str, expected_type: TokenType) -> dict[str, Any]:
    try:
        payload = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as exc:
        raise TokenExpiredError("Token has expired.") from exc
    except jwt.InvalidTokenError as exc:
        raise InvalidTokenError("Token is invalid.") from exc

    if payload.get("type") != expected_type.value:
        raise InvalidTokenError(f"Expected token type '{expected_type.value}'.")
    if not isinstance(payload.get("sub"), str) or not payload["sub"]:
        raise InvalidTokenError("Token is missing a valid subject claim.")
    if expected_type is TokenType.REFRESH and (
        not isinstance(payload.get("jti"), str) or not payload["jti"]
    ):
        raise InvalidTokenError("Refresh token is missing a valid token identifier.")
    return payload


def generate_refresh_secret() -> str:
    return secrets.token_urlsafe(48)


def hash_token_value(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def generate_api_key() -> tuple[str, str, str]:
    random_part = secrets.token_urlsafe(settings.API_KEY_BYTE_LENGTH)
    raw_key = f"{settings.API_KEY_PREFIX}{random_part}"
    key_hash = hash_token_value(raw_key)
    key_prefix = raw_key[: len(settings.API_KEY_PREFIX) + 8]
    return raw_key, key_hash, key_prefix
