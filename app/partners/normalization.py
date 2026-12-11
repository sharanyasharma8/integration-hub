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
    """Normalize a supplied child availability while preserving unknown as None."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    status = _availability_status(value, mapping)
    if status is None or status == "unknown":
        return None
    if status in {"in_stock", "available", "preorder"}:
        return True
    if status in {"out_of_stock", "unavailable", "discontinued"}:
        return False
    return None


def _fingerprint(record: Mapping[str, Any]) -> str:
    """Stable content fingerprint independent of JSON object key order."""
    return json.dumps(
        record,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def normalize_snapshot(
    *,
    partner_type: str,
    supported_schema_versions: set[str],
    schema_version: object,
    external_merchant_id: object,
    external_store_id: object,
    catalog_updated_at: object,
    raw_products: object,
    parse_product: Callable[[Mapping[str, Any]], dict[str, Any]],
    availability_mapping: Mapping[str, str],
    snapshot_factory: Callable[[dict[str, Any]], Any] | None = None,
    envelope_raw: object,
) -> Any:
    """Normalize a batch without inventing fields omitted by the source.

    Duplicate detection is performed over the complete batch before any record
    is accepted. Identical copies produce one accepted record and duplicate
    no-op records. If one external ID has multiple distinct source records,
    every record for that ID is quarantined.
    """
    if not isinstance(schema_version, str) or schema_version not in supported_schema_versions:
        raise UnsupportedPartnerSchemaError(
            f"Unsupported {partner_type} schema version: {schema_version!r}.",
            PartnerFailureClassification.PERMANENT_SCHEMA_ERROR,
        )

    merchant_id = _text(external_merchant_id)
    if merchant_id is None:
        raise PartnerPayloadError(
            "Partner catalog is missing a valid external merchant identifier.",
            PartnerFailureClassification.MALFORMED_RESPONSE,
        )
    store_id = _text(external_store_id)
    if store_id is None:
        raise PartnerPayloadError(
            "Partner catalog is missing a valid external store identifier.",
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
    records_by_external_id: dict[str, list[dict[str, Any]]] = {}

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

        declared_presence = parsed.get("_present_fields", set())
        if not isinstance(declared_presence, (set, frozenset)):
            _add_error(
                errors,
                "invalid_field_presence",
                "Adapter field-presence metadata must be a set of canonical field names.",
                "present_fields",
            )
            present_fields: set[str] = set()
        else:
            present_fields = set(declared_presence)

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

        # Validate values only when the partner actually supplied their source
        # keys. An omitted field is not a malformed field and is not added to
        # the DTO patch.
        if "product_name" in present_fields:
            product_name = _text(parsed.get("product_name"))
            if product_name is None:
                _add_error(
                    errors,
                    "invalid_product_name",
                    "A supplied product name must be non-empty text; this canonical field cannot be cleared.",
                    "product_name",
                )
            else:
                normalized_values["product_name"] = product_name

        if "price_amount" in present_fields:
            price = _decimal(parsed.get("price_amount"))
            if price is None:
                _add_error(
                    errors,
                    "invalid_price",
                    "A supplied product price must be a finite non-negative decimal amount.",
                    "price_amount",
                )
            else:
                normalized_values["price_amount"] = price

        if "currency_code" in present_fields:
            currency = _currency(parsed.get("currency_code"))
            if currency is None:
                _add_error(
                    errors,
                    "invalid_currency",
                    "A supplied currency must be a three-letter ASCII ISO currency code.",
                    "currency_code",
                )
            else:
                normalized_values["currency_code"] = currency

        if "availability_status" in present_fields:
            raw_availability = parsed.get("_availability_value")
            availability = _availability_status(
                raw_availability, availability_mapping
            )
            if availability is None:
                _add_error(
                    errors,
                    "invalid_availability",
                    f"A supplied availability value is unsupported: {raw_availability!r}.",
                    "availability_status",
                )
            else:
                normalized_values["availability_status"] = availability

        for field in ("description", "external_category_id", "category_name"):
            if field not in present_fields:
                continue
            value = parsed.get(field)
            if value is None:
                normalized_values[field] = None
            elif isinstance(value, str):
                normalized_values[field] = value.strip()
            else:
                _add_error(
                    errors,
                    f"invalid_{field}",
                    f"A supplied {field} must be text or null.",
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
                        "A supplied product update timestamp is not a valid ISO-8601 value.",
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
        if external_id is not None and not errors:
            product = {
                "external_product_id": external_id,
                **normalized_values,
                "present_fields": present_fields,
            }

        raw_copy = dict(record)
        entry = {
            "record_index": index,
            "raw_payload": raw_copy,
            "product": product,
            "adapter_errors": errors,
            "_external_product_id": external_id,
            "_fingerprint": _fingerprint(raw_copy),
        }
        records.append(entry)
        if external_id is not None:
            records_by_external_id.setdefault(external_id, []).append(entry)

    # Resolve duplicate groups only after seeing the entire batch. Conflicting
    # content quarantines every row with that external ID, including the
    # earliest and latest records; there is no first/last-wins policy.
    for external_id, group in records_by_external_id.items():
        distinct_fingerprints = {entry["_fingerprint"] for entry in group}
        if len(distinct_fingerprints) > 1:
            for entry in group:
                _add_error(
                    entry["adapter_errors"],
                    "conflicting_duplicate_product",
                    "This external product identifier occurs with conflicting content; all records in the identifier group are quarantined.",
                    "external_product_id",
                )
                entry["product"] = None
            continue

        # Identical source records are idempotent: retain the lowest-index
        # occurrence and classify every additional occurrence as a no-op.
        accepted = min(group, key=lambda entry: entry["record_index"])
        for entry in group:
            if entry is accepted:
                continue
            entry["product"] = None
            entry["adapter_errors"] = []
            _add_error(
                entry["adapter_errors"],
                "duplicate_identical_product",
                "Identical product record already appears in this batch; this occurrence is a duplicate no-op.",
                "external_product_id",
            )

    # Internal grouping metadata is deliberately not exposed in the canonical
    # DTO. It is used only for deterministic batch duplicate decisions.
    canonical_records = [
        {
            key: value
            for key, value in record.items()
            if not key.startswith("_")
        }
        for record in records
    ]

    snapshot_data = {
        "schema_version": schema_version,
        "external_merchant_id": merchant_id,
        "external_store_id": store_id,
        "catalog_updated_at": snapshot_time,
        "records": canonical_records,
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
        field = f"variants[{index}]"
        if not isinstance(value, Mapping):
            _add_error(
                errors,
                "malformed_variant",
                "Variant must be an object.",
                field,
            )
            continue
        variant_id = _text(value.get("external_variant_id"))
        name = _text(value.get("name"))
        if variant_id is None or name is None:
            _add_error(
                errors,
                "invalid_variant_identity",
                "Variant requires a non-empty partner identifier and name.",
                field,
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
                    f"{field}.sku",
                )
            else:
                variant["sku"] = sku.strip() if isinstance(sku, str) else None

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
                        f"{field}.price_override",
                    )
                else:
                    variant["price_override"] = price

        if "_availability_value" in value:
            raw_availability = value.get("_availability_value")
            if raw_availability is None:
                variant["availability"] = None
            else:
                available = _availability_bool(
                    raw_availability, availability_mapping
                )
                if available is None and not (
                        isinstance(raw_availability, str)
                        and raw_availability.strip().lower() == "unknown"
                    ):
                    _add_error(
                        errors,
                        "invalid_variant_availability",
                        "Variant availability is unsupported.",
                        f"{field}.availability",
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

        has_options = "options" in group
        raw_options = group.get("options")
        if has_options and not isinstance(raw_options, list):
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

        if required_value is False and minimum > 0:
            _add_error(
                errors,
                "invalid_modifier_required",
                "A modifier group with a positive minimum selection count cannot be marked optional.",
                f"{field}.is_required",
            )
        group_required = bool(required_value) or minimum > 0

        normalized_group: dict[str, Any] = {
            "external_group_id": group_id,
            "name": name,
            "minimum_selections": minimum,
            "maximum_selections": maximum,
            "is_required": group_required,
        }

        if has_options:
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
                if "price_adjustment" in option:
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
                        if available is None and raw_availability not in {"unknown"}:
                            _add_error(
                                errors,
                                "invalid_modifier_availability",
                                "Modifier option availability is unsupported.",
                                f"{option_field}.availability",
                            )
                        else:
                            option_value["availability"] = available
                options.append(option_value)
            normalized_group["options"] = options

        output.append(normalized_group)

    return output, errors


def require_object(payload: object, partner_type: str) -> Mapping[str, Any]:
    result = _mapping(payload)
    if result is None:
        raise PartnerPayloadError(
            f"{partner_type} catalog response must be a JSON object.",
            PartnerFailureClassification.MALFORMED_RESPONSE,
        )
    return result
