"""Explicit registry for supported partner adapters."""

from __future__ import annotations

from threading import RLock

from app.partners.alpha import PartnerAlphaAdapter
from app.partners.beta import PartnerBetaAdapter
from app.partners.errors import PartnerFailureClassification, PartnerError
from app.partners.protocol import PartnerAdapter

_registry: dict[str, PartnerAdapter] = {
    "alpha": PartnerAlphaAdapter(),
    "beta": PartnerBetaAdapter(),
}
_registry_lock = RLock()


def register_partner_adapter(adapter: PartnerAdapter, *, replace: bool = False) -> None:
    partner_type = adapter.partner_type.strip().lower()
    if not partner_type:
        raise ValueError("Partner adapter type must not be empty.")
    with _registry_lock:
        if partner_type in _registry and not replace:
            raise ValueError(f"Partner adapter {partner_type!r} is already registered.")
        _registry[partner_type] = adapter


def get_partner_adapter(partner_type: str) -> PartnerAdapter:
    key = partner_type.strip().lower()
    with _registry_lock:
        adapter = _registry.get(key)
    if adapter is None:
        raise PartnerError(
            f"Unsupported partner type: {partner_type!r}.",
            PartnerFailureClassification.PERMANENT_SCHEMA_ERROR,
        )
    return adapter
