"""Stable adapter interface consumed by catalog ingestion."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from app.schemas.catalog import CanonicalCatalogSnapshot


@runtime_checkable
class PartnerAdapter(Protocol):
    partner_type: str

    def normalize(self, payload: object) -> CanonicalCatalogSnapshot:
        """Validate and normalize one partner catalog response."""
        ...
