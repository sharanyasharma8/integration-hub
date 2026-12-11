from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.partners.settings import PartnerSettings


def test_local_development_simulators_are_enabled_by_default() -> None:
    assert PartnerSettings(ENVIRONMENT="development").simulators_enabled is True


def test_local_development_can_explicitly_disable_simulators() -> None:
    settings = PartnerSettings(
        ENVIRONMENT="development",
        PARTNER_SIMULATORS_ENABLED=False,
    )
    assert settings.simulators_enabled is False


def test_remote_partner_endpoints_require_https() -> None:
    with pytest.raises(ValidationError):
        PartnerSettings(PARTNER_ALPHA_CATALOG_URL="http://partner.example.test/catalog")


def test_production_rejects_simulator_enablement() -> None:
    with pytest.raises(ValidationError):
        PartnerSettings(
            ENVIRONMENT="production",
            PARTNER_SIMULATORS_ENABLED=True,
        )
