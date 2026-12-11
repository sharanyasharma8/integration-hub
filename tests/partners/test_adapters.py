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
    canonical_fields = {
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
    assert set(alpha_product).intersection(canonical_fields) == alpha_product["present_fields"]
    assert set(beta_product).intersection(canonical_fields) == beta_product["present_fields"]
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
    # Missing product_name is an omitted patch field, not a malformed value.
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


def test_conflicting_duplicate_identifiers_quarantine_every_record_in_group():
    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        read_fixture("alpha_edge_cases.json")
    )
    duplicate_records = [
        record for record in snapshot["records"]
        if record["raw_payload"].get("product_id") == "dup-1"
    ]

    assert len(duplicate_records) == 3
    assert all(record["product"] is None for record in duplicate_records)
    assert all(
        any(error["code"] == "conflicting_duplicate_product"
            for error in record["adapter_errors"])
        for record in duplicate_records
    )


def test_identical_duplicate_records_have_one_accepted_record_and_noop_copies():
    payload = read_fixture("alpha_equivalent.json")
    source = payload["items"][0]
    payload["items"] = [source, dict(source), dict(source)]

    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(payload)
    records = snapshot["records"]

    assert records[0]["product"] is not None
    assert records[1]["product"] is None
    assert records[2]["product"] is None
    assert records[1]["adapter_errors"][0]["code"] == "duplicate_identical_product"
    assert records[2]["adapter_errors"][0]["code"] == "duplicate_identical_product"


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

    required_snapshot_fields = {
        "external_merchant_id",
        "external_store_id",
    }
    if not required_snapshot_fields.issubset(CanonicalCatalogSnapshot.model_fields):
        pytest.skip(
            "Waiting for Account 1's revised snapshot identity fields; "
            "the normalization factory tests assert both values are retained."
        )

    alpha = PartnerAlphaAdapter().normalize(read_fixture("alpha_catalog.json"))
    beta = PartnerBetaAdapter().normalize(read_fixture("beta_catalog.json"))

    assert isinstance(alpha, CanonicalCatalogSnapshot)
    assert isinstance(beta, CanonicalCatalogSnapshot)
    assert alpha.external_merchant_id == "merchant-alpha-01"
    assert alpha.external_store_id == "store-alpha-01"
    assert beta.external_merchant_id == "merchant-beta-01"
    assert beta.external_store_id == "store-beta-01"
    assert alpha.records[0].product is not None
    assert beta.records[0].product is not None
    assert alpha.records[0].product.price_amount == Decimal("249.00")
    assert beta.records[0].product.price_amount == Decimal("199.00")
    assert len(alpha.records) == 3
    assert len(beta.records) == 3



def test_alpha_partial_update_with_only_product_name_does_not_invent_required_fields():
    payload = read_fixture("alpha_equivalent.json")
    payload["items"] = [
        {"product_id": "alpha-100", "product_name": "Updated Burger"}
    ]

    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(payload)
    product = snapshot["records"][0]["product"]

    assert product == {
        "external_product_id": "alpha-100",
        "product_name": "Updated Burger",
        "present_fields": {"product_name"},
    }
    assert product["present_fields"] == {
        key for key in product if key != "external_product_id" and key != "present_fields"
    }


def test_alpha_partial_update_with_only_availability_does_not_invent_other_fields():
    payload = read_fixture("alpha_equivalent.json")
    payload["items"] = [
        {"product_id": "alpha-100", "stock_status": "out_of_stock"}
    ]

    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(payload)
    product = snapshot["records"][0]["product"]

    assert product == {
        "external_product_id": "alpha-100",
        "availability_status": "out_of_stock",
        "present_fields": {"availability_status"},
    }


def test_beta_partial_update_can_omit_price_and_description():
    payload = read_fixture("beta_equivalent.json")
    product_source = payload["catalog"]["products"][0]
    product_source["amount"].pop("value")
    product_source["item"].pop("details")

    snapshot = PartnerBetaAdapter(snapshot_factory=identity_factory).normalize(payload)
    product = snapshot["records"][0]["product"]

    assert product["external_product_id"] == "logical-product-1"
    assert product["product_name"] == "Paneer Wrap"
    assert "price_amount" not in product
    assert "description" not in product
    assert "price_amount" not in product["present_fields"]
    assert "description" not in product["present_fields"]
    assert not snapshot["records"][0]["adapter_errors"]


def test_explicit_null_description_is_preserved_as_an_explicit_clear():
    payload = read_fixture("alpha_equivalent.json")
    payload["items"][0]["description"] = None

    product = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        payload
    )["records"][0]["product"]

    assert product["description"] is None
    assert "description" in product["present_fields"]


def test_omitted_and_explicitly_empty_variants_and_modifiers_are_distinct():
    payload = read_fixture("alpha_equivalent.json")
    payload["items"][0].pop("variants")
    payload["items"][0].pop("modifier_groups")
    omitted = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        payload
    )["records"][0]["product"]

    payload["items"][0]["variants"] = []
    payload["items"][0]["modifier_groups"] = []
    empty = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        payload
    )["records"][0]["product"]

    assert "variants" not in omitted
    assert "variants" not in omitted["present_fields"]
    assert "modifier_groups" not in omitted
    assert "modifier_groups" not in omitted["present_fields"]
    assert empty["variants"] == []
    assert "variants" in empty["present_fields"]
    assert empty["modifier_groups"] == []
    assert "modifier_groups" in empty["present_fields"]


def test_external_partner_merchant_and_store_ids_are_retained_in_snapshot_data():
    alpha = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        read_fixture("alpha_equivalent.json")
    )
    beta = PartnerBetaAdapter(snapshot_factory=identity_factory).normalize(
        read_fixture("beta_equivalent.json")
    )

    assert alpha["external_merchant_id"] == "merchant-test"
    assert alpha["external_store_id"] == "store-test"
    assert beta["external_merchant_id"] == "merchant-test"
    assert beta["external_store_id"] == "store-test"


@pytest.mark.parametrize(
    ("adapter", "payload", "field"),
    [
        (
            PartnerAlphaAdapter,
            {
                "merchant_id": "",
                "store_id": "store",
                "schema_version": "alpha-v1",
                "catalog_updated_at": None,
                "items": [],
            },
            "merchant",
        ),
        (
            PartnerAlphaAdapter,
            {
                "merchant_id": "merchant",
                "store_id": " ",
                "schema_version": "alpha-v1",
                "catalog_updated_at": None,
                "items": [],
            },
            "store",
        ),
        (
            PartnerBetaAdapter,
            {
                "merchant": {"id": 12},
                "location": {"id": "store"},
                "catalog": {"version": "beta-v2", "products": []},
            },
            "merchant",
        ),
        (
            PartnerBetaAdapter,
            {
                "merchant": {"id": "merchant"},
                "location": {"id": None},
                "catalog": {"version": "beta-v2", "products": []},
            },
            "store",
        ),
    ],
)
def test_invalid_partner_merchant_or_store_envelope_is_rejected(adapter, payload, field):
    with pytest.raises(PartnerPayloadError, match=field):
        adapter(snapshot_factory=identity_factory).normalize(payload)


def test_malformed_product_timestamp_is_a_record_level_error():
    payload = read_fixture("alpha_equivalent.json")
    payload["items"][0]["updated_at"] = "not-a-time"

    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(payload)
    record = snapshot["records"][0]

    assert record["product"] is None
    assert any(
        error["code"] == "invalid_product_timestamp"
        for error in record["adapter_errors"]
    )


def test_variant_and_modifier_option_unknown_availability_stays_none():
    payload = read_fixture("alpha_equivalent.json")
    item = payload["items"][0]
    item["variants"][0].pop("stock_status")
    item["variants"][0]["availability"] = False
    item["variants"].append(
        {
            "variant_id": "logical-variant-2",
            "variant_name": "Large",
            "variant_price": "239.00",
            "availability": True,
        }
    )
    item["variants"].append(
        {
            "variant_id": "logical-variant-3",
            "variant_name": "Unknown",
        }
    )
    item["modifier_groups"][0]["options"][0].pop("availability", None)
    item["modifier_groups"][0]["options"][1:2] = [
        {
            "option_id": "logical-option-2",
            "option_name": "No onions",
            "price_adjustment": "-5.00",
            "availability": False,
        }
    ]

    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(payload)
    product = snapshot["records"][0]["product"]
    variants = product["variants"]
    options = product["modifier_groups"][0]["options"]

    assert variants[0]["availability"] is False
    assert variants[1]["availability"] is True
    assert variants[2].get("availability") is None
    assert options[0].get("availability") is None
    assert options[1]["availability"] is False
    assert options[1]["price_adjustment"] == Decimal("-5.00")


def test_beta_missing_variant_and_option_availability_remain_none():
    payload = read_fixture("beta_equivalent.json")
    product_source = payload["catalog"]["products"][0]
    product_source["variants"][0].pop("availability")
    product_source["modifier_sets"][0]["choices"][0].pop("availability", None)

    snapshot = PartnerBetaAdapter(snapshot_factory=identity_factory).normalize(payload)
    product = snapshot["records"][0]["product"]

    assert product["variants"][0].get("availability") is None
    assert product["modifier_groups"][0]["options"][0].get("availability") is None


def test_explicit_null_product_name_or_price_is_an_error_but_omitted_is_not():
    payload = read_fixture("alpha_equivalent.json")
    payload["items"][0].pop("product_name")
    payload["items"][0].pop("product_price")
    valid_partial = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        payload
    )
    assert valid_partial["records"][0]["product"] is not None
    assert "product_name" not in valid_partial["records"][0]["product"]
    assert "price_amount" not in valid_partial["records"][0]["product"]

    payload["items"][0]["product_name"] = None
    payload["items"][0]["product_price"] = None
    invalid_supplied = PartnerAlphaAdapter(
        snapshot_factory=identity_factory
    ).normalize(payload)
    assert invalid_supplied["records"][0]["product"] is None
    codes = {
        error["code"]
        for error in invalid_supplied["records"][0]["adapter_errors"]
    }
    assert "invalid_product_name" in codes
    assert "invalid_price" in codes


def test_presence_is_never_inferred_from_a_non_null_parsed_value():
    payload = read_fixture("alpha_equivalent.json")
    payload["items"] = [
        {"product_id": "alpha-100", "product_name": "Name not present"}
    ]
    snapshot = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(payload)
    product = snapshot["records"][0]["product"]

    assert product["present_fields"] == {"product_name"}
    assert set(product).intersection(
        {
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
    ) == product["present_fields"] - {"product_name"}



def test_explicit_null_beta_amount_currency_is_not_replaced_by_location_fallback():
    payload = read_fixture("beta_equivalent.json")
    payload["catalog"]["products"][0]["amount"]["currency"] = None

    snapshot = PartnerBetaAdapter(snapshot_factory=identity_factory).normalize(payload)
    record = snapshot["records"][0]

    assert record["product"] is None
    assert any(
        error["code"] == "invalid_currency"
        for error in record["adapter_errors"]
    )



def test_explicit_empty_description_is_preserved_as_a_supplied_value():
    payload = read_fixture("alpha_equivalent.json")
    payload["items"][0]["description"] = ""

    product = PartnerAlphaAdapter(snapshot_factory=identity_factory).normalize(
        payload
    )["records"][0]["product"]

    assert product["description"] == ""
    assert "description" in product["present_fields"]


def _modifier_source_case(adapter_type: type[Any], fixture_name: str):
    payload = read_fixture(fixture_name)
    if adapter_type is PartnerAlphaAdapter:
        group = payload["items"][0]["modifier_groups"][0]
        return adapter_type(), payload, group, "options"
    group = payload["catalog"]["products"][0]["modifier_sets"][0]
    return adapter_type(), payload, group, "choices"


def _canonical_modifier_group(snapshot: Any):
    product = snapshot.records[0].product
    assert product is not None
    assert product.modifier_groups is not None
    return product.modifier_groups[0]


@pytest.mark.parametrize(
    ("adapter_type", "fixture_name"),
    [
        (PartnerAlphaAdapter, "alpha_equivalent.json"),
        (PartnerBetaAdapter, "beta_equivalent.json"),
    ],
    ids=["alpha", "beta"],
)
def test_canonical_modifier_options_preserve_omitted_empty_and_populated_presence(
    adapter_type: type[Any], fixture_name: str
):
    adapter, omitted_payload, omitted_group, source_key = _modifier_source_case(
        adapter_type, fixture_name
    )
    omitted_group.pop(source_key)
    omitted_snapshot = adapter.normalize(omitted_payload)
    omitted_group_dto = _canonical_modifier_group(omitted_snapshot)

    # Pydantic supplies the model's default [] value, but model_fields_set is
    # authoritative: the adapter did not request a destructive clear.
    assert omitted_group_dto.options == []
    assert "options" not in omitted_group_dto.model_fields_set
    assert "modifier_groups" in omitted_snapshot.records[0].product.model_fields_set

    adapter, empty_payload, empty_group, source_key = _modifier_source_case(
        adapter_type, fixture_name
    )
    empty_group[source_key] = []
    empty_snapshot = adapter.normalize(empty_payload)
    empty_group_dto = _canonical_modifier_group(empty_snapshot)

    assert empty_group_dto.options == []
    assert "options" in empty_group_dto.model_fields_set

    adapter, populated_payload, populated_group, source_key = _modifier_source_case(
        adapter_type, fixture_name
    )
    populated_snapshot = adapter.normalize(populated_payload)
    populated_group_dto = _canonical_modifier_group(populated_snapshot)

    assert len(populated_group_dto.options) == 1
    assert populated_group_dto.options[0].external_option_id == "logical-option-1"
    assert "options" in populated_group_dto.model_fields_set


@pytest.mark.parametrize(
    ("adapter_type", "fixture_name"),
    [
        (PartnerAlphaAdapter, "alpha_equivalent.json"),
        (PartnerBetaAdapter, "beta_equivalent.json"),
    ],
    ids=["alpha", "beta"],
)
@pytest.mark.parametrize("invalid_collection", [None, "not-an-array", {"bad": "shape"}])
def test_explicit_null_or_malformed_modifier_options_are_record_errors(
    adapter_type: type[Any], fixture_name: str, invalid_collection: object
):
    adapter, payload, group, source_key = _modifier_source_case(
        adapter_type, fixture_name
    )
    group[source_key] = invalid_collection

    snapshot = adapter.normalize(payload)
    record = snapshot.records[0]

    assert record.product is None
    assert any(
        error.code == "malformed_modifier_options"
        and error.field == "modifier_groups[0].options"
        for error in record.adapter_errors
    )


@pytest.mark.parametrize(
    ("adapter_type", "fixture_name"),
    [
        (PartnerAlphaAdapter, "alpha_equivalent.json"),
        (PartnerBetaAdapter, "beta_equivalent.json"),
    ],
    ids=["alpha", "beta"],
)
def test_canonical_modifier_option_availability_preserves_presence(
    adapter_type: type[Any], fixture_name: str
):
    adapter, omitted_payload, omitted_group, source_key = _modifier_source_case(
        adapter_type, fixture_name
    )
    omitted_choice = (
        omitted_group[source_key][0]
        if source_key in omitted_group and omitted_group[source_key]
        else None
    )
    if omitted_choice is None:
        pytest.fail("Fixture must include a modifier option for this regression.")
    if adapter_type is PartnerAlphaAdapter:
        omitted_choice.pop("availability", None)
    else:
        omitted_choice.pop("availability", None)

    omitted = _canonical_modifier_group(adapter.normalize(omitted_payload)).options[0]
    assert omitted.availability is None
    assert "availability" not in omitted.model_fields_set

    adapter, explicit_payload, explicit_group, source_key = _modifier_source_case(
        adapter_type, fixture_name
    )
    explicit_choice = explicit_group[source_key][0]
    if adapter_type is PartnerAlphaAdapter:
        explicit_choice["availability"] = False
    else:
        explicit_choice["availability"] = {"state": "unavailable"}

    explicit = _canonical_modifier_group(adapter.normalize(explicit_payload)).options[0]
    assert explicit.availability is False
    assert "availability" in explicit.model_fields_set


@pytest.mark.parametrize(
    ("adapter_type", "fixture_name"),
    [
        (PartnerAlphaAdapter, "alpha_equivalent.json"),
        (PartnerBetaAdapter, "beta_equivalent.json"),
    ],
    ids=["alpha", "beta"],
)
def test_malformed_nested_modifier_option_keeps_record_level_adapter_error(
    adapter_type: type[Any], fixture_name: str
):
    adapter, payload, group, source_key = _modifier_source_case(
        adapter_type, fixture_name
    )
    group[source_key] = ["not-an-option-object"]

    record = adapter.normalize(payload).records[0]

    assert record.product is None
    assert any(
        error.code == "malformed_modifier_option"
        and error.field == "modifier_groups[0].options[0]"
        for error in record.adapter_errors
    )


def test_partner_adapter_type_is_exposed_on_both_adapters():
    assert PartnerAlphaAdapter.partner_type == "alpha"
    assert PartnerBetaAdapter.partner_type == "beta"
