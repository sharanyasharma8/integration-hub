"""Bridge partner data to the canonical catalog schema.

The canonical DTOs are defined in app.schemas.catalog.
"""

from __future__ import annotations

from typing import Any


def build_canonical_snapshot(data: dict[str, Any]) -> Any:
    try:
        from app.schemas.catalog import CanonicalCatalogSnapshot
    except ImportError as exc:
        raise RuntimeError(
            "Canonical catalog DTO is unavailable. Ensure app.schemas.catalog.CanonicalCatalogSnapshot is installed before using partner adapters."
        ) from exc

    required_identity_fields = {"external_merchant_id", "external_store_id"}
    supported_fields = set(CanonicalCatalogSnapshot.model_fields)
    missing_identity_fields = required_identity_fields - supported_fields
    if missing_identity_fields:
        missing = ", ".join(sorted(missing_identity_fields))
        raise RuntimeError(
            "CanonicalCatalogSnapshot must include the required "
            f"{missing} fields before partner adapters can be used. "
            "Partner identity is never silently discarded."
        )

    return CanonicalCatalogSnapshot.model_validate(data)
