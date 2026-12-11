"""Security regressions for the local catalog demo setup helper."""

from __future__ import annotations

import pytest

from scripts.setup_catalog_demo import _validate_local_api_url


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("http://127.0.0.1:8000", "http://127.0.0.1:8000"),
        ("http://localhost:8000/", "http://localhost:8000"),
        ("https://[::1]:8443", "https://[::1]:8443"),
    ],
)
def test_demo_setup_accepts_loopback_origins_only(value: str, expected: str) -> None:
    assert _validate_local_api_url(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "https://attacker.example",
        "http://localhost.attacker.example:8000",
        "https://user:secret@localhost:8000",
        "https://localhost:8000/path",
        "https://localhost:8000/?target=https://attacker.example",
        "https://localhost:8000/#fragment",
        "http://127.0.0.1:invalid",
        "",
        "   ",
    ],
)
def test_demo_setup_rejects_remote_or_ambiguous_api_origins(value: str) -> None:
    with pytest.raises(ValueError):
        _validate_local_api_url(value)
