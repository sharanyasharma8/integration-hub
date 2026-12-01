import pytest
from pydantic import ValidationError

from app.schemas.auth import LoginRequest, RegisterRequest


@pytest.mark.parametrize("schema,payload", [
    (RegisterRequest, {"email": "user@example.com", "password": "x" * 73, "full_name": "User"}),
    (LoginRequest, {"email": "user@example.com", "password": "x" * 73}),
])
def test_auth_schemas_reject_bcrypt_passwords_over_72_bytes(schema, payload):
    with pytest.raises(ValidationError, match="72 UTF-8 bytes"):
        schema(**payload)
