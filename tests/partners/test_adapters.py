from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.partners.alpha import PartnerAlphaAdapter
from app.partners.beta import PartnerBetaAdapter
from app.partners.errors import PartnerPayloadError, UnsupportedPartnerSchemaError

FIXTURES = Path(__file__).parents[1] / "fixtures" / "partners"


def read_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def identity_factory(data: dict[str, Any]) -> dict[str, Any]:
    return data


def normalized_pair() -> tuple[dict[str, Any], dict[str, Any]]:
    alpha = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        read_fixture("alpha_equivalent.json")
    )
    beta = PartnerBetaAdapter(snapshot_factory=identity_factory).normalize(
        read_fixture("beta_equivalent.json")
    )
    return alpha, beta


def comparable_product(product: dict[str, Any]) -> dict[str, Any]:
    return {
        "partner_product_id": product["partner_product_id"],
        "name": product["name"],
        "description": product["description"],
        "price": product["price"],
        "currency": product["currency"],
        "availability": product["availability"],
        "category": product["category"],
        "updated_at": product["updated_at"],
        "variants": [
            {
                "partner_variant_id": item["partner_variant_id"],
                "name": item["name"],
                "price": item["price"],
                "currency": item["currency"],
                "availability": item["availability"],
            }
            for item in product["variants"]
        ],
        "modifier_groups": [
            {
                "partner_group_id": group["partner_group_id"],
                "name": group["name"],
                "required": group["required"],
                "min_selections": group["min_selections"],
                "max_selections": group["max_selections"],
                "options": [
                    {
                        "partner_option_id": option["partner_option_id"],
                        "name": option["name"],
                        "price_adjustment": option["price_adjustment"],
                        "currency": option["currency"],
                    }
                    for option in group["options"]
                ],
            }
            for group in product["modifier_groups"]
        ],
    }


def test_different_partner_contracts_normalize_to_equivalent_catalog_product() -> None:
    alpha, beta = normalized_pair()

    assert alpha["partner_type"] == "alpha"
    assert beta["partner_type"] == "beta"
    assert comparable_product(alpha["products"][0]) == comparable_product(beta["products"][0])
    assert alpha["products"][0]["price"] == Decimal("199.00")
    assert beta["products"][0]["price"] == Decimal("199.00")
    assert alpha["products"][0]["variants"][0]["price"] == Decimal("199.00")
    assert beta["products"][0]["modifier_groups"][0]["options"][0]["price_adjustment"] == Decimal("20.00")


def test_alpha_field_mapping_presence_and_raw_record_are_preserved() -> None:
    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        read_fixture("alpha_equivalent.json")
    )
    product = snapshot["products"][0]

    assert snapshot["merchant_id"] == "merchant-test"
    assert snapshot["store_id"] == "store-test"
    assert snapshot["schema_version"] == "alpha-v1"
    assert product["present_fields"] == sorted(read_fixture("alpha_equivalent.json")["items"][0])
    assert product["raw_record"]["product_price"] == "199.00"
    assert "description" in product["present_fields"]
    assert product["price"] == Decimal("199.00")
    assert product["category"] == {"code": "wraps", "name": "Wraps"}


def test_beta_nested_mapping_and_missing_description_presence() -> None:
    snapshot = PartnerBetaAdapter(snapshot_factory=identity_factory).normalize(
        read_fixture("beta_equivalent.json")
    )
    product = snapshot["products"][0]

    assert product["name"] == "Paneer Wrap"
    assert product["description"] == "Fresh paneer wrap"
    assert product["modifier_groups"][0]["options"][0]["price_adjustment"] == Decimal("20.00")
    assert product["raw_record"]["item"]["sku"] == "logical-product-1"

    beta_payload = read_fixture("beta_edge_cases.json")
    beta_payload["catalog"]["products"] = [
        {
            "item": {"sku": "no-description", "label": "Plain item"},
            "amount": {"value": "5.00", "currency": "INR"},
            "availability": {"state": "available"},
        }
    ]
    partial = PartnerBetaAdapter(snapshot_factory=identity_factory).normalize(beta_payload)
    assert "item.details" not in partial["products"][0]["present_fields"]
    assert "item.label" in partial["products"][0]["present_fields"]
    assert partial["products"][0]["description"] is None


def test_timestamps_are_timezone_aware_and_normalized_to_utc() -> None:
    alpha, beta = normalized_pair()
    product_time = alpha["products"][0]["updated_at"]
    beta_catalog_time = beta["catalog_updated_at"]

    assert product_time == datetime(2026, 12, 11, 9, 58, tzinfo=timezone.utc)
    assert beta_catalog_time == datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)
    assert product_time.utcoffset().total_seconds() == 0


def test_adapter_preserves_variant_and_modifier_selection_rules() -> None:
    snapshot = PartnerBetaAdapter(snapshot_factory=identity_factory).normalize(
        read_fixture("beta_catalog.json")
    )
    product = snapshot["products"][0]
    group = product["modifier_groups"][0]

    assert len(product["variants"]) == 2
    assert group["required"] is False
    assert group["min_selections"] == 0
    assert group["max_selections"] == 2
    assert group["options"][1]["price_adjustment"] == Decimal("45.00")


@pytest.mark.parametrize(
    ("adapter", "fixture"),
    [
        (PartnerAlphaAdapter, "alpha_edge_cases.json"),
        (PartnerBetaAdapter, "beta_edge_cases.json"),
    ],
)
def test_record_level_failures_are_structured_and_raw_data_is_retained(
    adapter: type[PartnerAlphaAdapter] | type[PartnerBetaAdapter],
    fixture: str,
) -> None:
    snapshot = adapter(snapshot_factory=identity_factory).normalize(read_fixture(fixture))
    codes = {item["code"] for item in snapshot["errors"]}

    assert "missing_product_identifier" in codes
    assert "missing_product_name" in codes
    assert "invalid_price" in codes
    assert "invalid_availability" in codes
    assert "unknown_category" in codes or fixture == "alpha_edge_cases.json"
    assert any(item["raw_record"] is not None for item in snapshot["errors"])
    assert all("message" in item and "field" in item for item in snapshot["errors"])


def test_duplicate_identical_products_are_ignored_and_conflicts_are_reported() -> None:
    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        read_fixture("alpha_edge_cases.json")
    )
    product_ids = [item["partner_product_id"] for item in snapshot["products"]]
    codes = [item["code"] for item in snapshot["errors"]]

    assert product_ids.count("dup-1") == 1
    assert "duplicate_identical_product" in codes
    assert "conflicting_duplicate_product" in codes


def test_missing_descriptions_are_not_treated_as_missing_product_names() -> None:
    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        read_fixture("alpha_edge_cases.json")
    )
    product = next(item for item in snapshot["products"] if item["partner_product_id"] == "no-description")
    assert product["description"] is None


@pytest.mark.parametrize(
    ("adapter", "fixture"),
    [
        (PartnerAlphaAdapter, "alpha_unsupported_version.json"),
        (PartnerBetaAdapter, "beta_unsupported_version.json"),
    ],
)
def test_unsupported_schema_versions_are_permanent(adapter: Any, fixture: str) -> None:
    with pytest.raises(UnsupportedPartnerSchemaError):
        adapter(snapshot_factory=identity_factory).normalize(read_fixture(fixture))


@pytest.mark.parametrize(
    ("adapter", "payload"),
    [
        (PartnerAlphaAdapter, []),
        (PartnerAlphaAdapter, {"merchant_id": "m", "store_id": "s", "schema_version": "alpha-v1", "items": "bad"}),
        (PartnerBetaAdapter, {"merchant": {}, "location": {}, "catalog": {"version": "beta-v2"}}),
        (PartnerBetaAdapter, {"merchant": [], "location": {}, "catalog": {"version": "beta-v2", "products": []}}),
    ],
)
def test_malformed_envelopes_are_rejected(adapter: Any, payload: object) -> None:
    with pytest.raises(PartnerPayloadError):
        adapter(snapshot_factory=identity_factory).normalize(payload)


def test_missing_and_invalid_timestamps_are_reported_without_losing_products() -> None:
    snapshot = PartnerBetaAdapter(snapshot_factory=identity_factory).normalize(
        read_fixture("beta_edge_cases.json")
    )
    codes = {item["code"] for item in snapshot["errors"]}

    assert snapshot["catalog_updated_at"] is None
    assert "invalid_or_missing_catalog_timestamp" in codes
    assert any(item["partner_product_id"] == "beta-dup" for item in snapshot["products"])



def test_negative_product_price_is_reported_as_invalid():
    payload = read_fixture("alpha_equivalent.json")
    payload["items"][0]["product_price"] = "-1.00"

    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(payload)

    assert "invalid_price" in {item["code"] for item in snapshot["errors"]}
    assert snapshot["products"][0]["price"] is None


def test_modifier_selection_limits_and_required_flag_are_validated():
    payload = read_fixture("alpha_equivalent.json")
    group = payload["items"][0]["modifier_groups"][0]
    group["required"] = "false"
    group["min_selections"] = 3
    group["max_selections"] = 1

    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(payload)

    codes = {item["code"] for item in snapshot["errors"]}
    assert "invalid_modifier_required" in codes
    assert "invalid_modifier_selection_limits" in codes
    assert snapshot["products"][0]["modifier_groups"][0]["required"] is False
    assert snapshot["products"][0]["modifier_groups"][0]["min_selections"] == 0
    assert snapshot["products"][0]["modifier_groups"][0]["max_selections"] == 1


def test_negative_modifier_adjustment_is_valid_and_preserved():
    payload = read_fixture("alpha_equivalent.json")
    payload["items"][0]["modifier_groups"][0]["options"][0]["price_adjustment"] = "-5.00"

    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(payload)

    assert snapshot["products"][0]["modifier_groups"][0]["options"][0]["price_adjustment"] == Decimal("-5.00")


def test_non_ascii_currency_code_is_rejected():
    payload = read_fixture("alpha_equivalent.json")
    payload["items"][0]["currency"] = "₹₹₹"

    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(payload)

    assert "invalid_currency" in {item["code"] for item in snapshot["errors"]}
