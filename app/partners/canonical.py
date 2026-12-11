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
            "Canonical catalog DTO is not available. Integrate Account 1's "
            "app.schemas.catalog.CanonicalCatalogSnapshot before using partner adapters."
        ) from exc

    required_identity_fields = {"external_merchant_id", "external_store_id"}
    supported_fields = set(CanonicalCatalogSnapshot.model_fields)
    missing_identity_fields = required_identity_fields - supported_fields
    if missing_identity_fields:
        missing = ", ".join(sorted(missing_identity_fields))
        raise RuntimeError(
            "Account 1's CanonicalCatalogSnapshot must add first-class "
            f"{missing} fields before partner adapters can be used. "
            "Partner identity is never silently discarded."
        )

    return CanonicalCatalogSnapshot.model_validate(data)
