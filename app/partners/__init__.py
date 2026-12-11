"""External partner integrations and deterministic local simulators."""

from app.partners.registry import get_partner_adapter, register_partner_adapter

__all__ = ["get_partner_adapter", "register_partner_adapter"]
