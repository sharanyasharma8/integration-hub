"""Validation tests for the shared canonical catalog contracts."""
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.schemas.catalog import (
    CanonicalAdapterError,
    CanonicalCatalogRecord,
    CanonicalCatalogSnapshot,
    CanonicalProduct,
    CanonicalModifierOption,
)


def test_product_patch_presence_distinguishes_omitted_null_and_empty():
    omitted = CanonicalProduct.model_validate(
        {"external_product_id": "sku-1", "present_fields": []}
    )
    explicitly_cleared = CanonicalProduct.model_validate(
        {
            "external_product_id": "sku-1",
            "description": None,
            "present_fields": ["description"],
        }
    )
    explicitly_empty = CanonicalProduct.model_validate(
        {
            "external_product_id": "sku-1",
            "variants": [],
            "present_fields": ["variants"],
        }
    )

    assert "description" not in omitted.present_fields
    assert explicitly_cleared.description is None
    assert "description" in explicitly_cleared.present_fields
    assert explicitly_empty.variants == []
    assert "variants" in explicitly_empty.present_fields


def test_present_fields_must_match_actual_source_keys():
    with pytest.raises(ValidationError, match="present_fields"):
        CanonicalProduct.model_validate(
            {"external_product_id": "sku-1", "present_fields": ["description"]}
        )

    with pytest.raises(ValidationError, match="present_fields"):
        CanonicalProduct.model_validate(
            {
                "external_product_id": "sku-1",
                "description": "New description",
                "present_fields": [],
            }
        )


def test_non_nullable_product_fields_cannot_be_explicitly_cleared():
    with pytest.raises(ValidationError, match="cannot be cleared"):
        CanonicalProduct.model_validate(
            {
                "external_product_id": "sku-1",
                "price_amount": None,
                "present_fields": ["price_amount"],
            }
        )


def test_modifier_price_adjustments_support_negative_amounts():
    option = CanonicalModifierOption(
        external_option_id="discount",
        name="Discount",
        price_adjustment=Decimal("-1.25"),
    )
    assert option.price_adjustment == Decimal("-1.25")


def test_explicit_null_collection_is_distinct_from_empty_collection():
    explicitly_null = CanonicalProduct.model_validate(
        {
            "external_product_id": "sku-2",
            "modifier_groups": None,
            "present_fields": ["modifier_groups"],
        }
    )
    explicitly_empty = CanonicalProduct.model_validate(
        {
            "external_product_id": "sku-2",
            "modifier_groups": [],
            "present_fields": ["modifier_groups"],
        }
    )

    assert explicitly_null.modifier_groups is None
    assert explicitly_empty.modifier_groups == []


def test_record_level_invalid_data_can_be_quarantined():
    record = CanonicalCatalogRecord(
        record_index=4,
        raw_payload={"id": "sku-bad", "price": "not-a-number"},
        product=None,
        adapter_errors=[
            CanonicalAdapterError(
                code="invalid_price",
                message="Partner price could not be converted to Decimal.",
                field="price",
            )
        ],
    )
    snapshot = CanonicalCatalogSnapshot(
        schema_version="1.0",
        external_merchant_id="partner-merchant-100",
        external_store_id="partner-store-200",
        catalog_updated_at=datetime(2026, 12, 10, tzinfo=timezone.utc),
        records=[record],
    )

    assert snapshot.records[0].product is None
    assert snapshot.records[0].raw_payload["price"] == "not-a-number"
    assert snapshot.records[0].adapter_errors[0].code == "invalid_price"


def test_malformed_whole_snapshot_is_rejected_separately():
    with pytest.raises(ValidationError):
        CanonicalCatalogSnapshot.model_validate(
            {"schema_version": "1.0", "records": [{"record_index": "not-an-index"}]}
        )


def test_canonical_product_keeps_decimal_values_and_rejects_unknown_patch_fields():
    product = CanonicalProduct.model_validate(
        {
            "external_product_id": "sku-3",
            "price_amount": "19.95",
            "present_fields": ["price_amount"],
        }
    )
    assert product.price_amount == Decimal("19.95")

    with pytest.raises(ValidationError, match="present_fields"):
        CanonicalProduct.model_validate(
            {"external_product_id": "sku-3", "present_fields": ["external_product_id"]}
        )



def test_snapshot_requires_nonempty_partner_merchant_and_store_identity():
    snapshot = CanonicalCatalogSnapshot.model_validate(
        {
            "schema_version": "1.0",
            "external_merchant_id": "merchant-external-1",
            "external_store_id": "store-external-1",
            "records": [],
        }
    )
    assert snapshot.external_merchant_id == "merchant-external-1"
    assert snapshot.external_store_id == "store-external-1"

    with pytest.raises(ValidationError):
        CanonicalCatalogSnapshot.model_validate(
            {
                "schema_version": "1.0",
                "external_store_id": "store-external-1",
                "records": [],
            }
        )

    with pytest.raises(ValidationError):
        CanonicalCatalogSnapshot.model_validate(
            {
                "schema_version": "1.0",
                "external_merchant_id": "   ",
                "external_store_id": "store-external-1",
                "records": [],
            }
        )

    with pytest.raises(ValidationError):
        CanonicalCatalogSnapshot.model_validate(
            {
                "schema_version": "1.0",
                "external_merchant_id": "merchant-external-1",
                "external_store_id": "",
                "records": [],
            }
        )
