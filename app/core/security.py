"""
Centralized cryptographic operations.

Every password hash, JWT encode/decode, and API key hash in the
system flows through this module. No other file should import
bcrypt, jwt, or hashlib directly — this keeps the entire security
surface auditable from a single place.
"""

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


# ---------------------------------------------------------------------------
# Password hashing (user login credentials)
# ---------------------------------------------------------------------------


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password with bcrypt for storage."""
    return _pwd_context.hash(plain_password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    return _pwd_context.verify(plain_password, hashed_password)


# ---------------------------------------------------------------------------
# JWT access / refresh tokens
# ---------------------------------------------------------------------------


def create_access_token(subject: str) -> str:
    """
    Create a short-lived JWT access token for a given user id (subject).
    Access tokens are stateless: possession of a valid signature and an
    unexpired `exp` claim is sufficient for authentication. They are
    never persisted server-side.
    """
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES
    )
    payload = {"sub": subject, "type": TokenType.ACCESS.value, "exp": expire}
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token_jwt(subject: str, jti: str) -> str:
    """
    Create a refresh token JWT. Unlike the access token, the refresh
    token's `jti` (JWT ID) corresponds to a row in the refresh_tokens
    table, which is what makes this token *revocable* — an attacker
    with a stolen refresh token can be locked out by deleting that row,
    which a purely stateless JWT would never allow.
    """
    expire = datetime.now(timezone.utc) + timedelta(
        days=settings.REFRESH_TOKEN_EXPIRE_DAYS
    )
    payload = {
        "sub": subject,
        "type": TokenType.REFRESH.value,
        "jti": jti,
        "exp": expire,
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str, expected_type: TokenType) -> dict[str, Any]:
    """
    Decode and validate a JWT, enforcing both signature validity and
    that the token's `type` claim matches what the caller expects
    (e.g. rejecting a refresh token presented as an access token).
    """
    try:
        payload = jwt.decode(
            token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM]
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenExpiredError("Token has expired.") from exc
    except jwt.InvalidTokenError as exc:
        raise InvalidTokenError("Token is invalid.") from exc

    if payload.get("type") != expected_type.value:
        raise InvalidTokenError(
            f"Expected token type '{expected_type.value}', got '{payload.get('type')}'."
        )
    return payload


# ---------------------------------------------------------------------------
# Refresh token opaque secret (stored hashed, compared on refresh)
# ---------------------------------------------------------------------------


def generate_refresh_secret() -> str:
    """
    Generate a cryptographically secure random secret used as the
    refresh token's `jti`/lookup value. This value (hashed) is what
    gets stored in the refresh_tokens table.
    """
    return secrets.token_urlsafe(48)


def hash_token_value(value: str) -> str:
    """
    SHA-256 hash for values we need to look up by exact match later
    (refresh token secrets, API keys). SHA-256 is used here instead of
    bcrypt because these are high-entropy random tokens, not
    human-chosen passwords — we need fast, deterministic equality
    lookups, not slow adaptive hashing.
    """
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# API keys
# ---------------------------------------------------------------------------


def generate_api_key() -> tuple[str, str, str]:
    """
    Generate a new API key.

    Returns a tuple of (raw_key, key_hash, key_prefix):
      - raw_key: the full secret, shown to the user exactly once.
      - key_hash: SHA-256 hash stored in the database.
      - key_prefix: a short, non-secret prefix (e.g. 'ihub_live_a1b2c3')
        stored in plaintext so keys can be identified in logs/UIs
        without ever exposing the secret itself.
    """
    random_part = secrets.token_urlsafe(settings.API_KEY_BYTE_LENGTH)
    raw_key = f"{settings.API_KEY_PREFIX}{random_part}"
    key_hash = hash_token_value(raw_key)
    key_prefix = raw_key[: len(settings.API_KEY_PREFIX) + 8]
    return raw_key, key_hash, key_prefix
