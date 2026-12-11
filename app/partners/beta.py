"""Adapter for Partner Beta's nested beta-v2 catalog API."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from app.schemas.catalog import CanonicalCatalogSnapshot

from app.partners.normalization import normalize_snapshot, require_object


class PartnerBetaAdapter:
    partner_type = "beta"
    supported_schema_versions = {"beta-v2"}
    availability_mapping = {
        "available": "in_stock",
        "in_stock": "in_stock",
        "unavailable": "out_of_stock",
        "out_of_stock": "out_of_stock",
        "sold_out": "out_of_stock",
        "backorder": "preorder",
        "preorder": "preorder",
        "retired": "discontinued",
        "discontinued": "discontinued",
        "unknown": "unknown",
    }

    def __init__(
        self,
        snapshot_factory: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        self._snapshot_factory = snapshot_factory

    def normalize(self, payload: object) -> CanonicalCatalogSnapshot:
        root = require_object(payload, self.partner_type)
        merchant = root.get("merchant")
        location = root.get("location")
        catalog = root.get("catalog")
        if not isinstance(merchant, Mapping):
            from app.partners.errors import (
                PartnerFailureClassification,
                PartnerPayloadError,
            )

            raise PartnerPayloadError(
                "Beta catalog response must contain a merchant object.",
                PartnerFailureClassification.MALFORMED_RESPONSE,
            )
        if not isinstance(location, Mapping):
            from app.partners.errors import (
                PartnerFailureClassification,
                PartnerPayloadError,
            )

            raise PartnerPayloadError(
                "Beta catalog response must contain a location object.",
                PartnerFailureClassification.MALFORMED_RESPONSE,
            )
        if not isinstance(catalog, Mapping):
            from app.partners.errors import (
                PartnerFailureClassification,
                PartnerPayloadError,
            )

            raise PartnerPayloadError(
                "Beta catalog response must contain a catalog object.",
                PartnerFailureClassification.MALFORMED_RESPONSE,
            )

        def parse_product(record: Mapping[str, Any]) -> dict[str, Any]:
            item = _mapping_or_empty(record.get("item"))
            amount = _mapping_or_empty(record.get("amount"))
            availability = _mapping_or_empty(record.get("availability"))
            taxonomy = _mapping_or_empty(record.get("taxonomy"))

            if "currency" in amount:
                currency_value = amount.get("currency")
            else:
                currency_value = location.get("currency")

            parsed: dict[str, Any] = {
                "external_product_id": item.get("sku"),
                "product_name": item.get("label"),
                "price_amount": amount.get("value"),
                "currency_code": currency_value,
                "_availability_value": availability.get("state"),
            }

            present_fields: set[str] = set()
            if "label" in item:
                present_fields.add("product_name")
            if "details" in item:
                present_fields.add("description")
                parsed["description"] = item.get("details")
            if "value" in amount:
                present_fields.add("price_amount")
            if "currency" in amount or "currency" in location:
                present_fields.add("currency_code")
            if "state" in availability:
                present_fields.add("availability_status")
            if "code" in taxonomy:
                present_fields.add("external_category_id")
                parsed["external_category_id"] = taxonomy.get("code")
            if "label" in taxonomy:
                present_fields.add("category_name")
                parsed["category_name"] = taxonomy.get("label")
            if "updated" in record:
                present_fields.add("source_updated_at")
                parsed["source_updated_at"] = record.get("updated")
            if "variants" in record:
                present_fields.add("variants")
                parsed["variants"] = _map_variants(record.get("variants"))
            if "modifier_sets" in record:
                present_fields.add("modifier_groups")
                parsed["modifier_groups"] = _map_modifier_groups(
                    record.get("modifier_sets")
                )
            parsed["_present_fields"] = present_fields
            return parsed

        return normalize_snapshot(
            partner_type=self.partner_type,
            supported_schema_versions=self.supported_schema_versions,
            schema_version=catalog.get("version"),
            external_merchant_id=merchant.get("id"),
            external_store_id=location.get("id"),
            catalog_updated_at=catalog.get("updated_at"),
            raw_products=catalog.get("products"),
            parse_product=parse_product,
            availability_mapping=self.availability_mapping,
            snapshot_factory=self._snapshot_factory,
            envelope_raw=dict(root),
        )


def _mapping_or_empty(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _map_variants(value: object) -> object:
    if value is None or not isinstance(value, list):
        return value
    output: list[Any] = []
    for variant in value:
        if not isinstance(variant, Mapping):
            output.append(variant)
            continue
        identity = _mapping_or_empty(variant.get("variant"))
        amount = _mapping_or_empty(variant.get("amount"))
        availability = _mapping_or_empty(variant.get("availability"))
        mapped: dict[str, Any] = {
            "external_variant_id": identity.get("sku"),
            "name": identity.get("label"),
        }
        if "sku" in variant:
            mapped["sku"] = variant.get("sku")
        if "value" in amount:
            mapped["price_override"] = amount.get("value")
        if "state" in availability:
            mapped["_availability_value"] = availability.get("state")
        output.append(mapped)
    return output


def _map_modifier_groups(value: object) -> object:
    if value is None or not isinstance(value, list):
        return value
    output: list[Any] = []
    for group in value:
        if not isinstance(group, Mapping):
            output.append(group)
            continue
        selection = _mapping_or_empty(group.get("selection"))
        mapped: dict[str, Any] = {
            "external_group_id": selection.get("code"),
            "name": selection.get("label"),
        }
        if "required" in selection:
            mapped["is_required"] = selection.get("required")
        if "min" in selection:
            mapped["minimum_selections"] = selection.get("min")
        if "max" in selection:
            mapped["maximum_selections"] = selection.get("max")

        if "choices" in group:
            choices = group["choices"]
            if choices is None or not isinstance(choices, list):
                mapped["options"] = choices
            else:
                options: list[Any] = []
                for choice in choices:
                    if not isinstance(choice, Mapping):
                        options.append(choice)
                        continue
                    option = _mapping_or_empty(choice.get("option"))
                    surcharge = _mapping_or_empty(choice.get("surcharge"))
                    availability = _mapping_or_empty(choice.get("availability"))
                    option_data: dict[str, Any] = {
                        "external_option_id": option.get("code"),
                        "name": option.get("label"),
                    }
                    if "value" in surcharge:
                        option_data["price_adjustment"] = surcharge.get("value")
                    if "state" in availability:
                        option_data["_availability_value"] = availability.get(
                            "state"
                        )
                    options.append(option_data)
                mapped["options"] = options
        output.append(mapped)
    return output
