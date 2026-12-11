"""Normalize partner records into Account 1's canonical catalog DTO contract."""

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


def _mapping(value: object) -> Mapping[str, Any] | None:
    return value if isinstance(value, Mapping) else None


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip()
    return normalized or None


def _decimal(value: object, *, allow_negative: bool = False) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError, AttributeError):
        return None
    if not amount.is_finite() or (amount < 0 and not allow_negative):
        return None
    return amount


def _currency(value: object) -> str | None:
    normalized = _text(value)
    if normalized is None:
        return None
    normalized = normalized.upper()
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


def _add_error(
    errors: list[dict[str, str]],
    code: str,
    message: str,
    field: str | None = None,
) -> None:
    error = {"code": code, "message": message}
    if field is not None:
        error["field"] = field
    errors.append(error)


def _availability_status(
    value: object,
    mapping: Mapping[str, str],
) -> str | None:
    normalized = _text(value)
    if normalized is None:
        return None
    return mapping.get(normalized.lower())


def _availability_bool(
    value: object,
    mapping: Mapping[str, str],
) -> bool | None:
    status = _availability_status(value, mapping)
    if status is None:
        return None
    if status in {"in_stock", "available", "preorder"}:
        return True
    if status in {"out_of_stock", "unavailable", "discontinued"}:
        return False
    return None


def normalize_snapshot(
    *,
    partner_type: str,
    supported_schema_versions: set[str],
    schema_version: object,
    merchant_id: object,
    store_id: object,
    catalog_updated_at: object,
    raw_products: object,
    parse_product: Callable[[Mapping[str, Any]], dict[str, Any]],
    availability_mapping: Mapping[str, str],
    snapshot_factory: Callable[[dict[str, Any]], Any] | None = None,
    envelope_raw: object,
) -> Any:
    """Build the shared snapshot shape; partner merchant/store scope stays with the connection."""
    if not isinstance(schema_version, str) or schema_version not in supported_schema_versions:
        raise UnsupportedPartnerSchemaError(
            f"Unsupported {partner_type} schema version: {schema_version!r}.",
            PartnerFailureClassification.PERMANENT_SCHEMA_ERROR,
        )
    if _text(merchant_id) is None:
        raise PartnerPayloadError(
            "Partner catalog is missing its merchant identifier.",
            PartnerFailureClassification.MALFORMED_RESPONSE,
        )
    if _text(store_id) is None:
        raise PartnerPayloadError(
            "Partner catalog is missing its store identifier.",
            PartnerFailureClassification.MALFORMED_RESPONSE,
        )
    if not isinstance(raw_products, list):
        raise PartnerPayloadError(
            "Partner catalog product collection must be an array.",
            PartnerFailureClassification.MALFORMED_RESPONSE,
        )

    if catalog_updated_at is None:
        snapshot_time = None
    else:
        snapshot_time = _timestamp(catalog_updated_at)
        if snapshot_time is None:
            raise PartnerPayloadError(
                "Partner catalog update timestamp is not a valid ISO-8601 value.",
                PartnerFailureClassification.MALFORMED_RESPONSE,
            )

    records: list[dict[str, Any]] = []
    first_record_by_id: dict[str, str] = {}

    for index, raw_record in enumerate(raw_products):
        errors: list[dict[str, str]] = []
        record = _mapping(raw_record)
        if record is None:
            _add_error(
                errors,
                "malformed_product_record",
                "Product record must be a JSON object.",
            )
            records.append(
                {
                    "record_index": index,
                    "raw_payload": raw_record,
                    "product": None,
                    "adapter_errors": errors,
                }
            )
            continue

        try:
            parsed = parse_product(record)
        except (TypeError, ValueError, KeyError) as exc:
            _add_error(
                errors,
                "malformed_product_record",
                f"Product record could not be mapped: {exc}",
            )
            records.append(
                {
                    "record_index": index,
                    "raw_payload": dict(record),
                    "product": None,
                    "adapter_errors": errors,
                }
            )
            continue

        external_id = _text(parsed.get("external_product_id"))
        if external_id is None:
            _add_error(
                errors,
                "missing_product_identifier",
                "Product has no usable partner product identifier.",
                "external_product_id",
            )

        product_name = _text(parsed.get("product_name"))
        if product_name is None:
            _add_error(
                errors,
                "missing_product_name",
                "Product has no usable product name.",
                "product_name",
            )

        present_fields = set(parsed.get("_present_fields", set()))
        unsupported_fields = present_fields - PATCHABLE_FIELDS
        if unsupported_fields:
            _add_error(
                errors,
                "unsupported_presence_field",
                "Adapter declared unsupported canonical fields: "
                + ", ".join(sorted(unsupported_fields)),
                "present_fields",
            )
            present_fields -= unsupported_fields

        normalized_values: dict[str, Any] = {}

        # Required persisted values must be present and valid before a record
        # can become a CanonicalProduct. Optional fields retain source presence.
        price_value = parsed.get("price_amount")
        price = _decimal(price_value)
        if price is None:
            _add_error(
                errors,
                "invalid_price",
                "Product price is missing or is not a finite non-negative decimal amount.",
                "price_amount",
            )
        elif "price_amount" in present_fields:
            normalized_values["price_amount"] = price

        currency = _currency(parsed.get("currency_code"))
        if currency is None:
            _add_error(
                errors,
                "invalid_currency",
                "Currency must be a three-letter ASCII ISO currency code.",
                "currency_code",
            )
        elif "currency_code" in present_fields:
            normalized_values["currency_code"] = currency

        availability = _availability_status(
            parsed.get("_availability_value"), availability_mapping
        )
        if availability is None:
            _add_error(
                errors,
                "invalid_availability",
                f"Unsupported availability value {parsed.get('_availability_value')!r}.",
                "availability_status",
            )
        elif "availability_status" in present_fields:
            normalized_values["availability_status"] = availability

        for field in ("description", "external_category_id", "category_name"):
            if field not in present_fields:
                continue
            value = parsed.get(field)
            if value is None:
                normalized_values[field] = None
            elif isinstance(value, str):
                normalized_values[field] = value.strip() or None
            else:
                _add_error(
                    errors,
                    f"invalid_{field}",
                    f"{field} must be text or null.",
                    field,
                )

        if "source_updated_at" in present_fields:
            source_updated_at = parsed.get("source_updated_at")
            if source_updated_at is None:
                normalized_values["source_updated_at"] = None
            else:
                timestamp = _timestamp(source_updated_at)
                if timestamp is None:
                    _add_error(
                        errors,
                        "invalid_product_timestamp",
                        "Product update timestamp is not a valid ISO-8601 value.",
                        "source_updated_at",
                    )
                else:
                    normalized_values["source_updated_at"] = timestamp

        if "variants" in present_fields:
            variants, variant_errors = _normalize_variants(
                parsed.get("variants"), availability_mapping
            )
            errors.extend(variant_errors)
            normalized_values["variants"] = variants

        if "modifier_groups" in present_fields:
            modifier_groups, modifier_errors = _normalize_modifier_groups(
                parsed.get("modifier_groups"), availability_mapping
            )
            errors.extend(modifier_errors)
            normalized_values["modifier_groups"] = modifier_groups

        product: dict[str, Any] | None = None
        if not errors and external_id is not None and product_name is not None:
            product = {
                "external_product_id": external_id,
                "product_name": product_name,
                "present_fields": present_fields,
                **normalized_values,
            }

        raw_copy = dict(record)
        if external_id is not None:
            fingerprint = json.dumps(
                raw_copy, sort_keys=True, separators=(",", ":"), default=str
            )
            previous = first_record_by_id.get(external_id)
            if previous is not None:
                duplicate_code = (
                    "duplicate_identical_product"
                    if previous == fingerprint
                    else "conflicting_duplicate_product"
                )
                duplicate_message = (
                    "An identical product identifier was repeated; this source record was skipped."
                    if duplicate_code == "duplicate_identical_product"
                    else "A product identifier was repeated with conflicting content; this source record was quarantined."
                )
                errors = []
                _add_error(
                    errors,
                    duplicate_code,
                    duplicate_message,
                    "external_product_id",
                )
                product = None
            else:
                first_record_by_id[external_id] = fingerprint

        records.append(
            {
                "record_index": index,
                "raw_payload": raw_copy,
                "product": product,
                "adapter_errors": errors,
            }
        )

    snapshot_data = {
        "schema_version": schema_version,
        "catalog_updated_at": snapshot_time,
        "records": records,
    }
    factory = snapshot_factory or build_canonical_snapshot
    return factory(snapshot_data)


def _normalize_variants(
    values: object,
    availability_mapping: Mapping[str, str],
) -> tuple[list[dict[str, Any]] | None, list[dict[str, str]]]:
    if values is None:
        return None, []
    if not isinstance(values, list):
        errors: list[dict[str, str]] = []
        _add_error(
            errors,
            "malformed_variants",
            "Variants must be an array or null.",
            "variants",
        )
        return [], errors

    output: list[dict[str, Any]] = []
    errors = []
    for index, value in enumerate(values):
        if not isinstance(value, Mapping):
            _add_error(
                errors,
                "malformed_variant",
                "Variant must be an object.",
                f"variants[{index}]",
            )
            continue
        variant_id = _text(value.get("external_variant_id"))
        name = _text(value.get("name"))
        if variant_id is None or name is None:
            _add_error(
                errors,
                "invalid_variant_identity",
                "Variant requires a non-empty partner identifier and name.",
                f"variants[{index}]",
            )
            continue

        variant: dict[str, Any] = {
            "external_variant_id": variant_id,
            "name": name,
        }
        if "sku" in value:
            sku = value.get("sku")
            if sku is not None and not isinstance(sku, str):
                _add_error(
                    errors,
                    "invalid_variant_sku",
                    "Variant SKU must be text or null.",
                    f"variants[{index}].sku",
                )
            else:
                variant["sku"] = _text(sku)

        if "price_override" in value:
            raw_price = value.get("price_override")
            if raw_price is None:
                variant["price_override"] = None
            else:
                price = _decimal(raw_price)
                if price is None:
                    _add_error(
                        errors,
                        "invalid_variant_price",
                        "Variant price override must be a finite non-negative decimal.",
                        f"variants[{index}].price_override",
                    )
                else:
                    variant["price_override"] = price

        if "_availability_value" in value:
            raw_availability = value.get("_availability_value")
            if raw_availability is None:
                variant["availability"] = None
            else:
                available = _availability_bool(raw_availability, availability_mapping)
                if available is None:
                    _add_error(
                        errors,
                        "invalid_variant_availability",
                        "Variant availability is unsupported.",
                        f"variants[{index}].availability",
                    )
                else:
                    variant["availability"] = available

        output.append(variant)
    return output, errors


def _normalize_modifier_groups(
    values: object,
    availability_mapping: Mapping[str, str],
) -> tuple[list[dict[str, Any]] | None, list[dict[str, str]]]:
    if values is None:
        return None, []
    if not isinstance(values, list):
        errors: list[dict[str, str]] = []
        _add_error(
            errors,
            "malformed_modifier_groups",
            "Modifier groups must be an array or null.",
            "modifier_groups",
        )
        return [], errors

    output: list[dict[str, Any]] = []
    errors = []
    for group_index, group in enumerate(values):
        field = f"modifier_groups[{group_index}]"
        if not isinstance(group, Mapping):
            _add_error(
                errors,
                "malformed_modifier_group",
                "Modifier group must be an object.",
                field,
            )
            continue

        group_id = _text(group.get("external_group_id"))
        name = _text(group.get("name"))
        if group_id is None or name is None:
            _add_error(
                errors,
                "invalid_modifier_group_identity",
                "Modifier group requires a non-empty identifier and name.",
                field,
            )
            continue

        raw_options = group.get("options", [])
        if not isinstance(raw_options, list):
            _add_error(
                errors,
                "malformed_modifier_options",
                "Modifier group options must be an array.",
                f"{field}.options",
            )
            raw_options = []

        minimum = group.get("minimum_selections")
        maximum = group.get("maximum_selections")
        required_value = group.get("is_required")
        if required_value is not None and not isinstance(required_value, bool):
            _add_error(
                errors,
                "invalid_modifier_required",
                "Modifier group required flag must be a boolean.",
                f"{field}.is_required",
            )
            required_value = None

        if minimum is None:
            minimum = 1 if required_value is True else 0
        if maximum is None:
            maximum = (
                max(1, minimum)
                if isinstance(minimum, int) and not isinstance(minimum, bool)
                else 1
            )

        valid_limits = (
            isinstance(minimum, int)
            and not isinstance(minimum, bool)
            and isinstance(maximum, int)
            and not isinstance(maximum, bool)
            and minimum >= 0
            and maximum >= minimum
        )
        if not valid_limits:
            _add_error(
                errors,
                "invalid_modifier_selection_limits",
                "Modifier selection limits must be non-negative integers and maximum must be >= minimum.",
                f"{field}.selection",
            )
            minimum, maximum = 0, 1

        options: list[dict[str, Any]] = []
        for option_index, option in enumerate(raw_options):
            option_field = f"{field}.options[{option_index}]"
            if not isinstance(option, Mapping):
                _add_error(
                    errors,
                    "malformed_modifier_option",
                    "Modifier option must be an object.",
                    option_field,
                )
                continue

            option_id = _text(option.get("external_option_id"))
            option_name = _text(option.get("name"))
            if option_id is None or option_name is None:
                _add_error(
                    errors,
                    "invalid_modifier_option_identity",
                    "Modifier option requires a non-empty identifier and name.",
                    option_field,
                )
                continue

            option_value: dict[str, Any] = {
                "external_option_id": option_id,
                "name": option_name,
            }
            if "price_adjustment" not in option:
                option_value["price_adjustment"] = Decimal("0.00")
            else:
                adjustment = _decimal(
                    option.get("price_adjustment"), allow_negative=True
                )
                if adjustment is None:
                    _add_error(
                        errors,
                        "invalid_modifier_price_adjustment",
                        "Modifier price adjustment must be a finite decimal amount.",
                        f"{option_field}.price_adjustment",
                    )
                else:
                    option_value["price_adjustment"] = adjustment

            if "_availability_value" in option:
                raw_availability = option.get("_availability_value")
                if raw_availability is None:
                    option_value["availability"] = None
                else:
                    available = _availability_bool(
                        raw_availability, availability_mapping
                    )
                    if available is None:
                        _add_error(
                            errors,
                            "invalid_modifier_availability",
                            "Modifier option availability is unsupported.",
                            f"{option_field}.availability",
                        )
                    else:
                        option_value["availability"] = available
            options.append(option_value)

        if required_value is False and minimum > 0:
            _add_error(
                errors,
                "invalid_modifier_required",
                "A modifier group with a positive minimum selection count cannot be marked optional.",
                f"{field}.is_required",
            )
        group_required = bool(required_value) or minimum > 0
        output.append(
            {
                "external_group_id": group_id,
                "name": name,
                "minimum_selections": minimum,
                "maximum_selections": maximum,
                "is_required": group_required,
                "options": options,
            }
        )

    return output, errors


def require_object(payload: object, partner_type: str) -> Mapping[str, Any]:
    result = _mapping(payload)
    if result is None:
        raise PartnerPayloadError(
            f"{partner_type} catalog response must be a JSON object.",
            PartnerFailureClassification.MALFORMED_RESPONSE,
        )
    return result
