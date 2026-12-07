"""Golden-vector tests for the Python/Java webhook wire contracts."""
import base64
import hashlib
import json
from pathlib import Path
import uuid

import pytest
from cryptography.exceptions import InvalidTag

from app.utils.hmac_signer import (
    PAYLOAD_FORMAT_VERSION,
    serialize_payload,
    sign_body,
    sign_payload,
    verify_body_signature,
)
from app.utils.webhook_crypto_contract import (
    build_associated_data,
    decode_aes256_key,
    decrypt_secret,
    encrypt_secret,
)

CONTRACT_FIXTURE_DIR = Path(__file__).parents[1] / "contracts" / "fixtures"


def _load_fixture(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_hmac_golden_vector_matches_exact_utf8_body_and_signature():
    fixture = _load_fixture(CONTRACT_FIXTURE_DIR / "webhook-hmac-sha256-v1.json")
    body = serialize_payload(fixture["payload"])

    assert PAYLOAD_FORMAT_VERSION == 1
    assert body.decode("utf-8") == fixture["canonical_body_utf8"]
    assert base64.b64encode(body).decode("ascii") == fixture["canonical_body_base64"]
    assert hashlib.sha256(body).hexdigest() == fixture["canonical_body_sha256"]
    assert sign_body(body, fixture["secret"]) == fixture["hmac_sha256_hex"]
    assert sign_payload(fixture["payload"], fixture["secret"]) == fixture["hmac_sha256_hex"]
    assert verify_body_signature(body, fixture["secret"], fixture["hmac_sha256_hex"])


def test_hmac_contract_rejects_non_json_non_finite_numbers():
    with pytest.raises(ValueError):
        serialize_payload({"not_json": float("nan")})


def test_aes_gcm_golden_vector_decrypts_with_webhook_bound_aad():
    fixture = _load_fixture(CONTRACT_FIXTURE_DIR / "webhook-secret-aes256gcm-v1.json")
    key = decode_aes256_key(fixture["key_base64"])
    webhook_id = uuid.UUID(fixture["webhook_id"])

    assert build_associated_data(webhook_id).decode("utf-8") == fixture["associated_data_utf8"]
    plaintext = decrypt_secret(
        fixture["envelope"],
        webhook_id=webhook_id,
        keys={fixture["key_id"]: key},
    )
    assert plaintext == fixture["plaintext"]


def test_aes_gcm_contract_fails_closed_on_wrong_webhook_or_unknown_key():
    fixture = _load_fixture(CONTRACT_FIXTURE_DIR / "webhook-secret-aes256gcm-v1.json")
    key = decode_aes256_key(fixture["key_base64"])

    with pytest.raises(InvalidTag):
        decrypt_secret(
            fixture["envelope"],
            webhook_id=uuid.uuid4(),
            keys={fixture["key_id"]: key},
        )

    with pytest.raises(ValueError, match="No AES-GCM key"):
        decrypt_secret(
            fixture["envelope"],
            webhook_id=fixture["webhook_id"],
            keys={},
        )


def test_aes_gcm_encryption_uses_fresh_nonces_and_round_trips():
    fixture = _load_fixture(CONTRACT_FIXTURE_DIR / "webhook-secret-aes256gcm-v1.json")
    key = decode_aes256_key(fixture["key_base64"])
    webhook_id = fixture["webhook_id"]
    keyring = {fixture["key_id"]: key}

    first = encrypt_secret(
        fixture["plaintext"],
        webhook_id=webhook_id,
        key_id=fixture["key_id"],
        key=key,
    )
    second = encrypt_secret(
        fixture["plaintext"],
        webhook_id=webhook_id,
        key_id=fixture["key_id"],
        key=key,
    )

    assert first != second
    assert decrypt_secret(first, webhook_id=webhook_id, keys=keyring) == fixture["plaintext"]
    assert decrypt_secret(second, webhook_id=webhook_id, keys=keyring) == fixture["plaintext"]


def test_aes_gcm_tampering_is_detected():
    fixture = _load_fixture(CONTRACT_FIXTURE_DIR / "webhook-secret-aes256gcm-v1.json")
    key = decode_aes256_key(fixture["key_base64"])
    parts = fixture["envelope"].split(":")
    changed = ("A" if parts[-1][0] != "A" else "B") + parts[-1][1:]
    tampered = ":".join((*parts[:-1], changed))

    with pytest.raises(InvalidTag):
        decrypt_secret(
            tampered,
            webhook_id=fixture["webhook_id"],
            keys={fixture["key_id"]: key},
        )
