import uuid

import jwt
import pytest

from app.core.config import settings
from app.core.security import TokenType, create_access_token, decode_token, generate_api_key, hash_token_value
from app.exceptions.custom_exceptions import InvalidTokenError


def test_access_token_round_trip_and_wrong_type_rejected(monkeypatch):
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "test-secret-key-that-is-long-enough-for-unit-tests")
    token = create_access_token(str(uuid.uuid4()))
    payload = decode_token(token, TokenType.ACCESS)
    assert payload["type"] == "access"
    with pytest.raises(InvalidTokenError):
        decode_token(token, TokenType.REFRESH)


def test_refresh_token_requires_subject_and_jti(monkeypatch):
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "test-secret-key-that-is-long-enough-for-unit-tests")
    missing_jti = jwt.encode(
        {"sub": str(uuid.uuid4()), "type": "refresh", "exp": 4102444800},
        settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM,
    )
    with pytest.raises(InvalidTokenError, match="token identifier"):
        decode_token(missing_jti, TokenType.REFRESH)


def test_api_key_is_random_and_only_hash_is_deterministic():
    raw, digest, prefix = generate_api_key()
    assert raw.startswith(prefix)
    assert digest == hash_token_value(raw)
    assert raw != digest
