"""Unit tests for catalog data-quality and source-time policy."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.schemas.catalog import CanonicalProduct
from app.services.catalog_quality import (
    CatalogRecordRejected,
    decimal_amount,
    effective_source_timestamp,
    validate_product,
)


def make_product(**overrides):
    values = {
        "external_product_id": "item-1",
        "product_name": "Paneer Wrap",
        "price_amount": Decimal("199.00"),
        "currency_code": "INR",
        "availability_status": "in_stock",
        "present_fields": [
            "product_name",
            "price_amount",
            "currency_code",
            "availability_status",
        ],
    }
    values.update(overrides)
    return CanonicalProduct.model_validate(values)


def test_decimal_precision_and_negative_adjustments():
    assert decimal_amount("199.00") == Decimal("199.00")
    assert decimal_amount("-5.00", allow_negative=True) == Decimal("-5.00")
    with pytest.raises(CatalogRecordRejected, match="non-negative"):
        decimal_amount("-1.00")
    with pytest.raises(CatalogRecordRejected, match="Numeric"):
        decimal_amount("12345678901.00")
    with pytest.raises(CatalogRecordRejected):
        decimal_amount("1.001")


def test_new_product_requires_all_persisted_mandatory_fields():
    product = CanonicalProduct.model_validate(
        {
            "external_product_id": "new-item",
            "product_name": "New item",
            "present_fields": ["product_name"],
        }
    )
    with pytest.raises(CatalogRecordRejected) as raised:
        validate_product(
            product,
            is_new=True,
            catalog_timestamp=datetime(2026, 12, 11, tzinfo=timezone.utc),
        )
    assert raised.value.code == "incomplete_new_product"


def test_existing_product_may_receive_a_partial_patch():
    product = CanonicalProduct.model_validate(
        {
            "external_product_id": "item-1",
            "description": "Changed copy",
            "present_fields": ["description"],
        }
    )
    timestamp = datetime(2026, 12, 11, tzinfo=timezone.utc)
    assert validate_product(product, is_new=False, catalog_timestamp=timestamp) == timestamp


def test_timestamp_falls_back_to_snapshot_and_normalizes_timezone():
    catalog_time = datetime(2026, 12, 11, 15, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    product = make_product()
    assert effective_source_timestamp(product, catalog_time) == datetime(
        2026, 12, 11, 10, 0, tzinfo=timezone.utc
    )


def test_missing_both_product_and_catalog_timestamp_is_rejected():
    product = make_product()
    with pytest.raises(CatalogRecordRejected) as raised:
        effective_source_timestamp(product, None)
    assert raised.value.code == "missing_source_timestamp"


def test_unknown_product_availability_remains_unknown_not_available():
    product = make_product(availability_status="unknown")
    validate_product(
        product,
        is_new=True,
        catalog_timestamp=datetime(2026, 12, 11, tzinfo=timezone.utc),
    )
    assert product.availability_status == "unknown"


def test_unknown_category_is_not_a_quality_error():
    product = make_product(
        external_category_id="partner-taxonomy-unknown",
        category_name="Merchant only category",
        present_fields=[
            "product_name",
            "price_amount",
            "currency_code",
            "availability_status",
            "external_category_id",
            "category_name",
        ],
    )
    validate_product(
        product,
        is_new=True,
        catalog_timestamp=datetime(2026, 12, 11, tzinfo=timezone.utc),
    )
    assert product.external_category_id == "partner-taxonomy-unknown"



def test_explicit_null_child_collections_are_rejected_instead_of_treated_as_empty():
    from app.schemas.catalog import CanonicalProduct
    from app.services.catalog_quality import CatalogRecordRejected, validate_product

    timestamp = datetime(2026, 12, 11, tzinfo=timezone.utc)
    for field in ("variants", "modifier_groups"):
        product = CanonicalProduct.model_validate(
            {
                "external_product_id": f"null-{field}",
                "product_name": "Product",
                "price_amount": Decimal("1.00"),
                "currency_code": "INR",
                "availability_status": "in_stock",
                field: None,
                "present_fields": [
                    "product_name",
                    "price_amount",
                    "currency_code",
                    "availability_status",
                    field,
                ],
            }
        )
        with pytest.raises(CatalogRecordRejected) as raised:
            validate_product(product, is_new=True, catalog_timestamp=timestamp)
        assert raised.value.code == (
            "null_variant_collection"
            if field == "variants"
            else "null_modifier_collection"
        )
