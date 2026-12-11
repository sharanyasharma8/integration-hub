"""Lazy bridge to Account 1's canonical catalog DTO.

This module intentionally defines no catalog Pydantic model. Account 1 owns
app.schemas.catalog and its CanonicalCatalogSnapshot contract.
"""

from __future__ import annotations

from typing import Any


def build_canonical_snapshot(data: dict[str, Any]) -> Any:
    try:
        from app.schemas.catalog import CanonicalCatalogSnapshot
    except ImportError as exc:
        raise RuntimeError(
            "Canonical catalog DTO is not available yet. Integrate Account 1's "
            "app.schemas.catalog.CanonicalCatalogSnapshot before using partner adapters."
        ) from exc

    return CanonicalCatalogSnapshot.model_validate(data)
