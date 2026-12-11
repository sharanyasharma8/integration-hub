"""Deterministic payload providers for the local Alpha and Beta simulators."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Any


def _load_fixture(name: str) -> dict[str, Any]:
    path = files("app.partners.fixtures").joinpath(name)
    return json.loads(path.read_text(encoding="utf-8"))


def alpha_catalog_payload() -> dict[str, Any]:
    return _load_fixture("alpha_catalog.json")


def beta_catalog_payload() -> dict[str, Any]:
    return _load_fixture("beta_catalog.json")
