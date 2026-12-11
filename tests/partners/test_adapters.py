"""Adapter tests exercise Account 1's canonical record contract."""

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


def codes(snapshot: dict[str, Any]) -> set[str]:
    return {
        error["code"]
        for record in snapshot["records"]
        for error in record["adapter_errors"]
    }


def comparable_product(product: dict[str, Any]) -> dict[str, Any]:
    return {
        "external_product_id": product["external_product_id"],
        "product_name": product["product_name"],
        "description": product.get("description"),
        "price_amount": product.get("price_amount"),
        "currency_code": product.get("currency_code"),
        "availability_status": product.get("availability_status"),
        "external_category_id": product.get("external_category_id"),
        "category_name": product.get("category_name"),
        "source_updated_at": product.get("source_updated_at"),
        "variants": product.get("variants"),
        "modifier_groups": product.get("modifier_groups"),
        "present_fields": product["present_fields"],
    }


def normalized_pair() -> tuple[dict[str, Any], dict[str, Any]]:
    alpha = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        read_fixture("alpha_equivalent.json")
    )
    beta = PartnerBetaAdapter(snapshot_factory=identity_factory).normalize(
        read_fixture("beta_equivalent.json")
    )
    return alpha, beta


def test_different_partner_contracts_produce_equivalent_canonical_products():
    alpha, beta = normalized_pair()

    assert alpha["schema_version"] == "alpha-v1"
    assert beta["schema_version"] == "beta-v2"
    alpha_product = alpha["records"][0]["product"]
    beta_product = beta["records"][0]["product"]

    assert comparable_product(alpha_product) == comparable_product(beta_product)
    assert alpha_product["external_product_id"] == "logical-product-1"
    assert alpha_product["price_amount"] == Decimal("199.00")
    assert beta_product["price_amount"] == Decimal("199.00")
    assert alpha_product["availability_status"] == "in_stock"


def test_canonical_field_presence_and_original_partner_records_are_preserved():
    alpha_payload = read_fixture("alpha_equivalent.json")
    beta_payload = read_fixture("beta_equivalent.json")
    alpha = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        alpha_payload
    )
    beta = PartnerBetaAdapter(snapshot_factory=identity_factory).normalize(
        beta_payload
    )

    alpha_record = alpha["records"][0]
    beta_record = beta["records"][0]
    alpha_product = alpha_record["product"]
    beta_product = beta_record["product"]

    expected_presence = {
        "product_name",
        "description",
        "price_amount",
        "currency_code",
        "availability_status",
        "external_category_id",
        "category_name",
        "source_updated_at",
        "variants",
        "modifier_groups",
    }
    assert alpha_product["present_fields"] == expected_presence
    assert beta_product["present_fields"] == expected_presence
    assert alpha_record["raw_payload"] == alpha_payload["items"][0]
    assert beta_record["raw_payload"] == beta_payload["catalog"]["products"][0]


def test_decimal_values_and_timezone_aware_timestamps_are_preserved():
    alpha, beta = normalized_pair()
    alpha_product = alpha["records"][0]["product"]
    beta_product = beta["records"][0]["product"]

    assert alpha_product["price_amount"] == Decimal("199.00")
    assert alpha_product["variants"][0]["price_override"] == Decimal("199.00")
    assert alpha_product["source_updated_at"] == datetime(
        2026, 12, 11, 9, 58, tzinfo=timezone.utc
    )
    assert beta_product["source_updated_at"] == datetime(
        2026, 12, 11, 9, 58, tzinfo=timezone.utc
    )
    assert alpha["catalog_updated_at"] == datetime(
        2026, 12, 11, 10, 0, tzinfo=timezone.utc
    )


def test_modifier_selections_and_negative_adjustments_are_normalized():
    payload = read_fixture("alpha_catalog.json")
    payload["items"][1]["modifier_groups"][0]["options"][0][
        "price_adjustment"
    ] = "-5.00"
    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        payload
    )
    fries = snapshot["records"][1]["product"]
    group = fries["modifier_groups"][0]

    assert group["is_required"] is True
    assert group["minimum_selections"] == 1
    assert group["maximum_selections"] == 1
    assert group["options"][0]["price_adjustment"] == Decimal("-5.00")


def test_unknown_categories_are_preserved_for_downstream_unmapped_handling():
    payload = read_fixture("alpha_equivalent.json")
    payload["items"][0]["category_code"] = "unmapped-partner-taxonomy"
    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        payload
    )
    product = snapshot["records"][0]["product"]

    assert product["external_category_id"] == "unmapped-partner-taxonomy"
    assert product["category_name"] == "Wraps"


@pytest.mark.parametrize(
    ("adapter", "fixture"),
    [
        (PartnerAlphaAdapter, "alpha_edge_cases.json"),
        (PartnerBetaAdapter, "beta_edge_cases.json"),
    ],
)
def test_bad_source_records_are_retained_with_structured_canonical_errors(
    adapter: type[PartnerAlphaAdapter] | type[PartnerBetaAdapter],
    fixture: str,
):
    snapshot = adapter(snapshot_factory=identity_factory).normalize(
        read_fixture(fixture)
    )
    all_codes = codes(snapshot)

    assert "missing_product_identifier" in all_codes
    assert "missing_product_name" in all_codes
    assert "invalid_price" in all_codes
    assert "invalid_availability" in all_codes
    assert any(record["product"] is None for record in snapshot["records"])
    assert all(
        "raw_payload" in record and "record_index" in record
        for record in snapshot["records"]
    )
    assert all(
        set(error).issubset({"code", "message", "field"})
        for record in snapshot["records"]
        for error in record["adapter_errors"]
    )


def test_identical_and_conflicting_duplicate_identifiers_are_distinguished():
    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        read_fixture("alpha_edge_cases.json")
    )
    records = snapshot["records"]

    assert records[0]["product"] is not None
    assert records[1]["product"] is None
    assert records[1]["adapter_errors"][0]["code"] == "duplicate_identical_product"
    assert records[2]["product"] is None
    assert records[2]["adapter_errors"][0]["code"] == "conflicting_duplicate_product"


def test_missing_description_is_omitted_but_explicit_null_is_a_clear():
    payload = read_fixture("alpha_equivalent.json")
    payload["items"][0].pop("description")
    omitted = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        payload
    )["records"][0]["product"]

    payload["items"][0]["description"] = None
    explicitly_cleared = PartnerAlphaAdapter(
        snapshot_factory=identity_factory
    ).normalize(payload)["records"][0]["product"]

    assert "description" not in omitted
    assert "description" not in omitted["present_fields"]
    assert explicitly_cleared["description"] is None
    assert "description" in explicitly_cleared["present_fields"]


def test_explicit_empty_collections_are_distinct_from_absent_collections():
    payload = read_fixture("alpha_equivalent.json")
    payload["items"][0].pop("variants")
    absent = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        payload
    )["records"][0]["product"]

    payload["items"][0]["variants"] = []
    present_empty = PartnerAlphaAdapter(
        snapshot_factory=identity_factory
    ).normalize(payload)["records"][0]["product"]

    assert "variants" not in absent
    assert "variants" not in absent["present_fields"]
    assert present_empty["variants"] == []
    assert "variants" in present_empty["present_fields"]


def test_missing_product_timestamp_is_optional_and_naive_timestamp_is_assumed_utc():
    payload = read_fixture("alpha_equivalent.json")
    payload["items"][0].pop("updated_at")
    no_timestamp = PartnerAlphaAdapter(
        snapshot_factory=identity_factory
    ).normalize(payload)
    product = no_timestamp["records"][0]["product"]
    assert "source_updated_at" not in product["present_fields"]

    payload["items"][0]["updated_at"] = "2026-12-11T09:58:00"
    naive = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        payload
    )["records"][0]["product"]
    assert naive["source_updated_at"].tzinfo == timezone.utc


def test_missing_snapshot_timestamp_is_supported_but_invalid_timestamp_is_rejected():
    payload = read_fixture("beta_equivalent.json")
    payload["catalog"].pop("updated_at")
    snapshot = PartnerBetaAdapter(snapshot_factory=identity_factory).normalize(
        payload
    )
    assert snapshot["catalog_updated_at"] is None

    payload["catalog"]["updated_at"] = "not-a-timestamp"
    with pytest.raises(PartnerPayloadError, match="catalog update timestamp"):
        PartnerBetaAdapter(snapshot_factory=identity_factory).normalize(payload)


def test_negative_base_price_and_invalid_modifier_limits_are_record_errors():
    payload = read_fixture("alpha_equivalent.json")
    payload["items"][0]["product_price"] = "-2.00"
    payload["items"][0]["modifier_groups"][0]["min_selections"] = 3
    payload["items"][0]["modifier_groups"][0]["max_selections"] = 1

    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        payload
    )
    record = snapshot["records"][0]

    assert record["product"] is None
    assert "invalid_price" in {
        error["code"] for error in record["adapter_errors"]
    }
    assert "invalid_modifier_selection_limits" in {
        error["code"] for error in record["adapter_errors"]
    }


def test_non_ascii_currency_and_invalid_nested_structures_are_rejected():
    payload = read_fixture("alpha_equivalent.json")
    payload["items"][0]["currency"] = "₹₹₹"
    payload["items"][0]["variants"] = {"not": "an array"}

    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        payload
    )
    record = snapshot["records"][0]

    assert record["product"] is None
    assert "invalid_currency" in {
        error["code"] for error in record["adapter_errors"]
    }
    assert "malformed_variants" in {
        error["code"] for error in record["adapter_errors"]
    }


@pytest.mark.parametrize(
    ("adapter", "payload"),
    [
        (
            PartnerAlphaAdapter,
            {
                "merchant_id": "m",
                "store_id": "s",
                "schema_version": "alpha-v99",
                "catalog_updated_at": None,
                "items": [],
            },
        ),
        (
            PartnerBetaAdapter,
            {
                "merchant": {"id": "m"},
                "location": {"id": "s"},
                "catalog": {
                    "version": "beta-v99",
                    "updated_at": None,
                    "products": [],
                },
            },
        ),
    ],
)
def test_unsupported_partner_schema_versions_are_permanent(adapter, payload):
    with pytest.raises(UnsupportedPartnerSchemaError):
        adapter(snapshot_factory=identity_factory).normalize(payload)


@pytest.mark.parametrize(
    ("adapter", "payload"),
    [
        (PartnerAlphaAdapter, []),
        (
            PartnerAlphaAdapter,
            {
                "merchant_id": "m",
                "store_id": "s",
                "schema_version": "alpha-v1",
                "catalog_updated_at": None,
                "items": "not-an-array",
            },
        ),
        (
            PartnerBetaAdapter,
            {
                "merchant": {},
                "location": {},
                "catalog": {"version": "beta-v2", "products": []},
            },
        ),
        (
            PartnerBetaAdapter,
            {
                "merchant": [],
                "location": {},
                "catalog": {"version": "beta-v2", "products": []},
            },
        ),
    ],
)
def test_malformed_partner_envelopes_are_rejected(adapter, payload):
    with pytest.raises(PartnerPayloadError):
        adapter(snapshot_factory=identity_factory).normalize(payload)


def test_default_adapter_paths_validate_against_account1_canonical_dto():
    from app.schemas.catalog import CanonicalCatalogSnapshot

    alpha = PartnerAlphaAdapter().normalize(read_fixture("alpha_catalog.json"))
    beta = PartnerBetaAdapter().normalize(read_fixture("beta_catalog.json"))

    assert isinstance(alpha, CanonicalCatalogSnapshot)
    assert isinstance(beta, CanonicalCatalogSnapshot)
    assert alpha.records[0].product is not None
    assert beta.records[0].product is not None
    assert alpha.records[0].product.price_amount == Decimal("249.00")
    assert beta.records[0].product.price_amount == Decimal("199.00")
    assert len(alpha.records) == 3
    assert len(beta.records) == 3
