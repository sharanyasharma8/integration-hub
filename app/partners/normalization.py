"""Shared deterministic validation and canonical-field assembly."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from app.partners.canonical import build_canonical_snapshot
from app.partners.errors import (
    PartnerFailureClassification,
    PartnerPayloadError,
    UnsupportedPartnerSchemaError,
)

KNOWN_CATEGORY_CODES = {
    "burgers", "wraps", "drinks", "sides", "desserts", "salads", "snacks",
}


def _mapping(value: object) -> Mapping[str, Any] | None:
    return value if isinstance(value, Mapping) else None


def _decimal(value: object, *, allow_negative: bool = False) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not amount.is_finite() or (amount < 0 and not allow_negative):
        return None
    return amount


def _currency(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().upper()
    return normalized if re.fullmatch(r"[A-Z]{3}", normalized) else None


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        result = datetime.fromisoformat(text)
    except ValueError:
        return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def _issue(
    issues: list[dict[str, Any]],
    *,
    code: str,
    message: str,
    record_index: int | None = None,
    partner_record_id: str | None = None,
    field: str | None = None,
    raw_record: object = None,
    severity: str = "error",
) -> None:
    issues.append({
        "code": code,
        "message": message,
        "record_index": record_index,
        "partner_record_id": partner_record_id,
        "field": field,
        "severity": severity,
        "raw_record": raw_record,
    })


def _normalize_availability(
    value: object,
    *,
    mapping: Mapping[str, str],
    issues: list[dict[str, Any]],
    index: int,
    record_id: str | None,
    field: str,
    raw_record: object,
) -> str:
    key = str(value).strip().lower() if value is not None else ""
    normalized = mapping.get(key)
    if normalized is None:
        _issue(
            issues,
            code="invalid_availability",
            message=f"Unsupported availability value {value!r}.",
            record_index=index,
            partner_record_id=record_id,
            field=field,
            raw_record=raw_record,
        )
        return "unknown"
    return normalized


def normalize_snapshot(
    *,
    partner_type: str,
    supported_schema_versions: set[str],
    schema_version: object,
    merchant_id: object,
    store_id: object,
    catalog_updated_at: object,
    raw_products: object,
    parse_product: Callable[[Mapping[str, Any], list[dict[str, Any]], int], dict[str, Any]],
    availability_mapping: Mapping[str, str],
    snapshot_factory: Callable[[dict[str, Any]], Any] | None = None,
    envelope_raw: object,
) -> Any:
    if not isinstance(schema_version, str) or schema_version not in supported_schema_versions:
        raise UnsupportedPartnerSchemaError(
            f"Unsupported {partner_type} schema version: {schema_version!r}.",
            PartnerFailureClassification.PERMANENT_SCHEMA_ERROR,
        )
    if not isinstance(merchant_id, str) or not merchant_id.strip():
        raise PartnerPayloadError(
            "Partner catalog is missing its merchant identifier.",
            PartnerFailureClassification.MALFORMED_RESPONSE,
        )
    if not isinstance(store_id, str) or not store_id.strip():
        raise PartnerPayloadError(
            "Partner catalog is missing its store identifier.",
            PartnerFailureClassification.MALFORMED_RESPONSE,
        )
    if not isinstance(raw_products, list):
        raise PartnerPayloadError(
            "Partner catalog product collection must be an array.",
            PartnerFailureClassification.MALFORMED_RESPONSE,
        )

    issues: list[dict[str, Any]] = []
    snapshot_time = _timestamp(catalog_updated_at)
    if snapshot_time is None:
        _issue(
            issues,
            code="invalid_or_missing_catalog_timestamp",
            message="Catalog update timestamp is missing or invalid.",
            field="catalog_updated_at",
            raw_record=envelope_raw,
        )

    products: list[dict[str, Any]] = []
    seen: dict[str, str] = {}
    for index, raw_record in enumerate(raw_products):
        record = _mapping(raw_record)
        if record is None:
            _issue(
                issues,
                code="malformed_product_record",
                message="Product record must be a JSON object.",
                record_index=index,
                raw_record=raw_record,
            )
            continue

        parsed = parse_product(record, issues, index)
        product_id = parsed.get("partner_product_id")
        product_name = parsed.get("name")
        raw_copy = dict(raw_record)

        if not isinstance(product_id, str) or not product_id.strip():
            _issue(
                issues,
                code="missing_product_identifier",
                message="Product has no usable partner product identifier.",
                record_index=index,
                field="partner_product_id",
                raw_record=raw_copy,
            )
            continue
        if not isinstance(product_name, str) or not product_name.strip():
            _issue(
                issues,
                code="missing_product_name",
                message="Product has no usable product name.",
                record_index=index,
                partner_record_id=product_id,
                field="name",
                raw_record=raw_copy,
            )
            continue

        price = _decimal(parsed.get("price_value"))
        if price is None:
            _issue(
                issues,
                code="invalid_price",
                message="Product price is missing or is not a finite decimal amount.",
                record_index=index,
                partner_record_id=product_id,
                field="price",
                raw_record=raw_copy,
            )

        currency = _currency(parsed.get("currency"))
        if currency is None:
            _issue(
                issues,
                code="invalid_currency",
                message="Currency must be a three-letter alphabetic code.",
                record_index=index,
                partner_record_id=product_id,
                field="currency",
                raw_record=raw_copy,
            )
            currency = None

        availability = _normalize_availability(
            parsed.get("availability_value"),
            mapping=availability_mapping,
            issues=issues,
            index=index,
            record_id=product_id,
            field="availability",
            raw_record=raw_copy,
        )

        description_value = parsed.get("description")
        if isinstance(description_value, str):
            description = description_value.strip() or None
        elif description_value is None:
            description = None
        else:
            description = None
            _issue(
                issues,
                code="invalid_description",
                message="Product description must be text or null.",
                record_index=index,
                partner_record_id=product_id,
                field="description",
                raw_record=raw_copy,
            )

        category_value = parsed.get("category_code")
        category_code = (
            category_value.strip().lower()
            if isinstance(category_value, str) and category_value.strip()
            else None
        )
        category_name_value = parsed.get("category_name")
        category_name = (
            category_name_value.strip()
            if isinstance(category_name_value, str) and category_name_value.strip()
            else None
        )
        if category_code and category_code not in KNOWN_CATEGORY_CODES:
            _issue(
                issues,
                code="unknown_category",
                message=f"Category code {category_code!r} is not in the known demo taxonomy.",
                record_index=index,
                partner_record_id=product_id,
                field="category_code",
                raw_record=raw_copy,
                severity="warning",
            )

        updated_at = _timestamp(parsed.get("updated_at"))
        if updated_at is None:
            _issue(
                issues,
                code="invalid_or_missing_product_timestamp",
                message="Product update timestamp is missing or invalid.",
                record_index=index,
                partner_record_id=product_id,
                field="updated_at",
                raw_record=raw_copy,
            )

        normalized = {
            "partner_product_id": product_id.strip(),
            "name": product_name.strip(),
            "description": description,
            "price": price,
            "currency": currency,
            "availability": availability,
            "category": {
                "code": category_code,
                "name": category_name,
            },
            "updated_at": updated_at,
            "present_fields": sorted(set(parsed.get("present_fields") or [])),
            "raw_record": raw_copy,
            "variants": _normalize_variants(
                parsed.get("variants"), issues, index, product_id, currency
            ),
            "modifier_groups": _normalize_modifier_groups(
                parsed.get("modifier_groups"), issues, index, product_id, currency
            ),
        }

        fingerprint = json.dumps(raw_copy, sort_keys=True, separators=(",", ":"), default=str)
        previous = seen.get(product_id)
        if previous is not None:
            if previous == fingerprint:
                _issue(
                    issues,
                    code="duplicate_identical_product",
                    message="An identical product identifier was repeated; the duplicate was ignored.",
                    record_index=index,
                    partner_record_id=product_id,
                    field="partner_product_id",
                    raw_record=raw_copy,
                    severity="warning",
                )
            else:
                _issue(
                    issues,
                    code="conflicting_duplicate_product",
                    message="A product identifier was repeated with conflicting content; the later record was ignored.",
                    record_index=index,
                    partner_record_id=product_id,
                    field="partner_product_id",
                    raw_record=raw_copy,
                )
            continue

        seen[product_id] = fingerprint
        products.append(normalized)

    data = {
        "partner_type": partner_type,
        "merchant_id": merchant_id.strip(),
        "store_id": store_id.strip(),
        "schema_version": schema_version,
        "catalog_updated_at": snapshot_time,
        "products": products,
        "errors": issues,
        "raw_payload": envelope_raw,
    }
    factory = snapshot_factory or build_canonical_snapshot
    return factory(data)


def _normalize_variants(
    values: object,
    issues: list[dict[str, Any]],
    product_index: int,
    product_id: str,
    fallback_currency: str | None,
) -> list[dict[str, Any]]:
    if values is None:
        return []
    if not isinstance(values, list):
        _issue(
            issues,
            code="malformed_variants",
            message="Variants must be an array.",
            record_index=product_index,
            partner_record_id=product_id,
            field="variants",
        )
        return []
    output: list[dict[str, Any]] = []
    for variant_index, value in enumerate(values):
        if not isinstance(value, Mapping):
            _issue(
                issues,
                code="malformed_variant",
                message="Variant must be an object.",
                record_index=product_index,
                partner_record_id=product_id,
                field=f"variants[{variant_index}]",
                raw_record=value,
            )
            continue
        variant_id = value.get("partner_variant_id")
        name = value.get("name")
        if not isinstance(variant_id, str) or not variant_id.strip() or not isinstance(name, str) or not name.strip():
            _issue(
                issues,
                code="invalid_variant_identity",
                message="Variant requires an identifier and a name.",
                record_index=product_index,
                partner_record_id=product_id,
                field=f"variants[{variant_index}]",
                raw_record=value.get("raw_record", value),
            )
            continue
        price = _decimal(value.get("price_value"))
        if price is None:
            _issue(
                issues,
                code="invalid_variant_price",
                message="Variant price is missing or invalid.",
                record_index=product_index,
                partner_record_id=product_id,
                field=f"variants[{variant_index}].price",
                raw_record=value.get("raw_record", value),
            )
        currency = _currency(value.get("currency") or fallback_currency)
        if currency is None:
            _issue(
                issues,
                code="invalid_variant_currency",
                message="Variant currency must be a three-letter alphabetic code.",
                record_index=product_index,
                partner_record_id=product_id,
                field=f"variants[{variant_index}].currency",
                raw_record=value.get("raw_record", value),
            )
            currency = None
        variant_fields = set(value.get("present_fields") or [])
        variant_availability = value.get("availability") or "unknown"
        if variant_availability == "unknown" and {
            "stock_status", "availability.state"
        }.intersection(variant_fields):
            _issue(
                issues,
                code="invalid_variant_availability",
                message="Variant availability value is unsupported.",
                record_index=product_index,
                partner_record_id=product_id,
                field=f"variants[{variant_index}].availability",
                raw_record=value.get("raw_record", value),
            )
        output.append({
            "partner_variant_id": variant_id.strip(),
            "name": name.strip(),
            "price": price,
            "currency": currency,
            "availability": variant_availability,
            "present_fields": sorted(variant_fields),
            "raw_record": value.get("raw_record", value),
        })
    return output


def _normalize_modifier_groups(
    values: object,
    issues: list[dict[str, Any]],
    product_index: int,
    product_id: str,
    fallback_currency: str | None,
) -> list[dict[str, Any]]:
    if values is None:
        return []
    if not isinstance(values, list):
        _issue(
            issues,
            code="malformed_modifier_groups",
            message="Modifier groups must be an array.",
            record_index=product_index,
            partner_record_id=product_id,
            field="modifier_groups",
        )
        return []
    output: list[dict[str, Any]] = []
    for group_index, group in enumerate(values):
        if not isinstance(group, Mapping):
            _issue(
                issues,
                code="malformed_modifier_group",
                message="Modifier group must be an object.",
                record_index=product_index,
                partner_record_id=product_id,
                field=f"modifier_groups[{group_index}]",
                raw_record=group,
            )
            continue
        group_id = group.get("partner_group_id")
        group_name = group.get("name")
        if not isinstance(group_id, str) or not group_id.strip() or not isinstance(group_name, str) or not group_name.strip():
            _issue(
                issues,
                code="invalid_modifier_group_identity",
                message="Modifier group requires an identifier and a name.",
                record_index=product_index,
                partner_record_id=product_id,
                field=f"modifier_groups[{group_index}]",
                raw_record=group.get("raw_record", group),
            )
            continue
        options: list[dict[str, Any]] = []
        option_values = group.get("options") or []
        if not isinstance(option_values, list):
            _issue(
                issues,
                code="malformed_modifier_options",
                message="Modifier options must be an array.",
                record_index=product_index,
                partner_record_id=product_id,
                field=f"modifier_groups[{group_index}].options",
                raw_record=option_values,
            )
            option_values = []
        for option_index, option in enumerate(option_values):
            if not isinstance(option, Mapping):
                _issue(
                    issues,
                    code="malformed_modifier_option",
                    message="Modifier option must be an object.",
                    record_index=product_index,
                    partner_record_id=product_id,
                    field=f"modifier_groups[{group_index}].options[{option_index}]",
                    raw_record=option,
                )
                continue
            option_id = option.get("partner_option_id")
            option_name = option.get("name")
            if not isinstance(option_id, str) or not option_id.strip() or not isinstance(option_name, str) or not option_name.strip():
                _issue(
                    issues,
                    code="invalid_modifier_option_identity",
                    message="Modifier option requires an identifier and a name.",
                    record_index=product_index,
                    partner_record_id=product_id,
                    field=f"modifier_groups[{group_index}].options[{option_index}]",
                    raw_record=option.get("raw_record", option),
                )
                continue
            adjustment_value = option.get("price_adjustment_value")
            adjustment = (
                Decimal("0")
                if adjustment_value is None
                else _decimal(adjustment_value, allow_negative=True)
            )
            if adjustment is None:
                _issue(
                    issues,
                    code="invalid_modifier_price_adjustment",
                    message="Modifier price adjustment is not a finite decimal amount.",
                    record_index=product_index,
                    partner_record_id=product_id,
                    field=f"modifier_groups[{group_index}].options[{option_index}].price_adjustment",
                    raw_record=option.get("raw_record", option),
                )
            adjustment_currency = _currency(option.get("currency") or fallback_currency)
            if adjustment_currency is None:
                _issue(
                    issues,
                    code="invalid_modifier_currency",
                    message="Modifier currency must be a three-letter ISO currency code.",
                    record_index=product_index,
                    partner_record_id=product_id,
                    field=f"modifier_groups[{group_index}].options[{option_index}].currency",
                    raw_record=option.get("raw_record", option),
                )
            options.append({
                "partner_option_id": option_id.strip(),
                "name": option_name.strip(),
                "price_adjustment": adjustment,
                "currency": adjustment_currency,
                "present_fields": sorted(set(option.get("present_fields") or [])),
                "raw_record": option.get("raw_record", option),
            })

        required_value = group.get("required", False)
        if not isinstance(required_value, bool):
            _issue(
                issues,
                code="invalid_modifier_required",
                message="Modifier group required flag must be a boolean.",
                record_index=product_index,
                partner_record_id=product_id,
                field=f"modifier_groups[{group_index}].required",
                raw_record=group.get("raw_record", group),
            )
            required_value = False

        min_selections = group.get("min_selections")
        max_selections = group.get("max_selections")
        if min_selections is None:
            min_selections = 1 if required_value else 0
        if max_selections is None:
            max_selections = max(1, len(options)) if required_value else len(options)

        invalid_limits = (
            isinstance(min_selections, bool)
            or not isinstance(min_selections, int)
            or isinstance(max_selections, bool)
            or not isinstance(max_selections, int)
            or min_selections < 0
            or max_selections < 0
            or min_selections > max_selections
            or max_selections > len(options)
        )
        if invalid_limits:
            _issue(
                issues,
                code="invalid_modifier_selection_limits",
                message="Modifier min/max selections must be non-negative integers, min must not exceed max, and max cannot exceed the option count.",
                record_index=product_index,
                partner_record_id=product_id,
                field=f"modifier_groups[{group_index}].selection",
                raw_record=group.get("raw_record", group),
            )
            # Keep the DTO payload internally consistent while retaining the
            # original invalid values and error details in raw_record/issues.
            min_selections = 1 if required_value and options else 0
            max_selections = len(options)
        required = min_selections > 0
        output.append({
            "partner_group_id": group_id.strip(),
            "name": group_name.strip(),
            "required": required,
            "min_selections": min_selections,
            "max_selections": max_selections,
            "options": options,
            "present_fields": sorted(set(group.get("present_fields") or [])),
            "raw_record": group.get("raw_record", group),
        })
    return output


def require_object(payload: object, partner_type: str) -> Mapping[str, Any]:
    result = _mapping(payload)
    if result is None:
        raise PartnerPayloadError(
            f"{partner_type} catalog response must be a JSON object.",
            PartnerFailureClassification.MALFORMED_RESPONSE,
        )
    return result
