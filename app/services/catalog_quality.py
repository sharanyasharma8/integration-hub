"""Deterministic catalog record validation and outcome policy."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import pycountry

from app.schemas.catalog import CanonicalProduct

VALID_AVAILABILITY = frozenset(
    {"available", "unavailable", "in_stock", "out_of_stock", "preorder", "discontinued", "unknown"}
)
PATCHABLE_FIELDS = frozenset(
    {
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
)
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


class CatalogRecordRejected(ValueError):
    def __init__(self, code: str, message: str, field: str | None = None) -> None:
        self.code = code
        self.message = message
        self.field = field
        super().__init__(message)

    def as_dict(self) -> dict[str, str]:
        result = {"code": self.code, "message": self.message}
        if self.field is not None:
            result["field"] = self.field
        return result


def decimal_amount(value: object, *, allow_negative: bool = False) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise CatalogRecordRejected(
            "invalid_price", "Price must be a finite decimal amount.", "price_amount"
        ) from exc
    if not amount.is_finite() or (amount < 0 and not allow_negative):
        raise CatalogRecordRejected(
            "invalid_price", "Price must be finite and non-negative.", "price_amount"
        )
    if amount.as_tuple().exponent < -2 or amount.adjusted() > 9:
        raise CatalogRecordRejected(
            "invalid_price", "Price must fit the database Numeric(12, 2) precision.", "price_amount"
        )
    return amount.quantize(Decimal("0.01"))


def effective_source_timestamp(
    product: CanonicalProduct,
    catalog_timestamp: datetime | None,
) -> datetime:
    supplied = product.source_updated_at
    value = supplied if supplied is not None else catalog_timestamp
    if value is None:
        raise CatalogRecordRejected(
            "missing_source_timestamp",
            "Product has no source update timestamp and the catalog snapshot has no timestamp fallback.",
            "source_updated_at",
        )
    if value.tzinfo is None or value.utcoffset() is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def validate_product(
    product: CanonicalProduct,
    *,
    is_new: bool,
    catalog_timestamp: datetime | None,
) -> datetime:
    if not product.external_product_id or len(product.external_product_id) > 255:
        raise CatalogRecordRejected(
            "invalid_product_identifier", "External product identifier is invalid.", "external_product_id"
        )

    if not product.present_fields.issubset(PATCHABLE_FIELDS):
        raise CatalogRecordRejected(
            "unsupported_presence_field", "Product contains an unsupported present_fields entry.", "present_fields"
        )

    if is_new:
        mandatory = {
            "product_name": product.product_name,
            "price_amount": product.price_amount,
            "currency_code": product.currency_code,
            "availability_status": product.availability_status,
        }
        missing = [field for field, value in mandatory.items() if value is None]
        if missing:
            raise CatalogRecordRejected(
                "incomplete_new_product",
                "A new product requires name, price, currency and availability.",
                missing[0],
            )

    if product.product_name is not None:
        name = product.product_name.strip()
        if not name or len(name) > 500:
            raise CatalogRecordRejected(
                "invalid_product_name", "Product name must contain 1 to 500 characters.", "product_name"
            )

    if product.price_amount is not None:
        decimal_amount(product.price_amount)

    if product.currency_code is not None:
        currency_code = product.currency_code.strip().upper()
        if (
            not _CURRENCY_RE.fullmatch(currency_code)
            or currency_code in {"XXX", "XTS"}
            or pycountry.currencies.get(alpha_3=currency_code) is None
        ):
            raise CatalogRecordRejected(
                "invalid_currency",
                "Currency must be a recognised ISO 4217 currency code.",
                "currency_code",
            )

    if product.availability_status is not None and product.availability_status not in VALID_AVAILABILITY:
        raise CatalogRecordRejected(
            "invalid_availability", "Product availability is not a supported catalog status.", "availability_status"
        )

    if "variants" in product.present_fields and product.variants is None:
        raise CatalogRecordRejected(
            "null_variant_collection",
            "A supplied variants collection must be an array; use an empty array to clear variants.",
            "variants",
        )
    if "modifier_groups" in product.present_fields and product.modifier_groups is None:
        raise CatalogRecordRejected(
            "null_modifier_collection",
            "A supplied modifier_groups collection must be an array; use an empty array to clear modifier groups.",
            "modifier_groups",
        )

    for field_name, value in (
        ("external_category_id", product.external_category_id),
        ("category_name", product.category_name),
    ):
        if value is not None and len(value) > 255:
            raise CatalogRecordRejected(
                "invalid_category", f"{field_name} exceeds 255 characters.", field_name
            )

    for variant in product.variants or []:
        if not variant.external_variant_id or not variant.name:
            raise CatalogRecordRejected(
                "invalid_variant", "Variant identifier and name are required.", "variants"
            )
        if variant.price_override is not None:
            decimal_amount(variant.price_override)
        if variant.sku is not None and len(variant.sku) > 128:
            raise CatalogRecordRejected("invalid_variant_sku", "Variant SKU exceeds 128 characters.", "variants")

    for group in product.modifier_groups or []:
        if group.maximum_selections < group.minimum_selections:
            raise CatalogRecordRejected(
                "invalid_modifier_selection_limits", "Modifier maximum selections cannot be below minimum.", "modifier_groups"
            )
        if group.maximum_selections > len(group.options):
            raise CatalogRecordRejected(
                "invalid_modifier_selection_limits",
                "Modifier maximum selections cannot exceed the number of options.",
                "modifier_groups",
            )
        for option in group.options:
            if not option.external_option_id or not option.name:
                raise CatalogRecordRejected(
                    "invalid_modifier_option", "Modifier option identifier and name are required.", "modifier_groups"
                )
            decimal_amount(option.price_adjustment, allow_negative=True)

    return effective_source_timestamp(product, catalog_timestamp)


def record_errors(record: Any) -> list[dict[str, Any]]:
    """Convert Account 2's adapter errors to safe canonical error dictionaries."""
    errors: list[dict[str, Any]] = []
    for error in getattr(record, "adapter_errors", []) or []:
        if hasattr(error, "model_dump"):
            errors.append(error.model_dump(mode="json"))
        elif isinstance(error, dict):
            errors.append(
                {
                    "code": str(error.get("code", "adapter_error"))[:100],
                    "message": str(error.get("message", "Partner record was rejected."))[:1000],
                    "field": error.get("field"),
                }
            )
        else:
            errors.append(
                {"code": "adapter_error", "message": "Partner record was rejected."}
            )
    return errors


def external_product_id(record: Any) -> str | None:
    raw = getattr(record, "raw_payload", None)
    if isinstance(raw, dict):
        for candidate in ("product_id", "sku", "external_product_id"):
            value = raw.get(candidate)
            if isinstance(value, str) and value.strip():
                return value.strip()[:255]
        item = raw.get("item")
        if isinstance(item, dict):
            value = item.get("sku")
            if isinstance(value, str) and value.strip():
                return value.strip()[:255]
    product = getattr(record, "product", None)
    value = getattr(product, "external_product_id", None)
    return value if isinstance(value, str) else None
