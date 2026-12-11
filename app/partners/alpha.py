"""Adapter for Partner Alpha's flat alpha-v1 catalog API."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from app.schemas.catalog import CanonicalCatalogSnapshot

from app.partners.normalization import normalize_snapshot, require_object


class PartnerAlphaAdapter:
    partner_type = "alpha"
    supported_schema_versions = {"alpha-v1"}
    availability_mapping = {
        "in_stock": "in_stock",
        "available": "in_stock",
        "out_of_stock": "out_of_stock",
        "unavailable": "out_of_stock",
        "sold_out": "out_of_stock",
        "preorder": "preorder",
        "backorder": "preorder",
        "discontinued": "discontinued",
        "retired": "discontinued",
        "unknown": "unknown",
    }

    def __init__(
        self,
        snapshot_factory: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        self._snapshot_factory = snapshot_factory

    def normalize(self, payload: object) -> CanonicalCatalogSnapshot:
        root = require_object(payload, self.partner_type)
        if "items" not in root:
            from app.partners.errors import (
                PartnerFailureClassification,
                PartnerPayloadError,
            )

            raise PartnerPayloadError(
                "Alpha catalog response is missing its items array.",
                PartnerFailureClassification.MALFORMED_RESPONSE,
            )

        def parse_product(record: Mapping[str, Any]) -> dict[str, Any]:
            parsed: dict[str, Any] = {
                "external_product_id": record.get("product_id"),
                "product_name": record.get("product_name"),
                "price_amount": record.get("product_price"),
                "currency_code": record.get("currency"),
                "_availability_value": record.get("stock_status"),
            }
            presence_map = {
                "product_name": "product_name",
                "description": "description",
                "product_price": "price_amount",
                "currency": "currency_code",
                "stock_status": "availability_status",
                "category_code": "external_category_id",
                "category_name": "category_name",
                "updated_at": "source_updated_at",
                "variants": "variants",
                "modifier_groups": "modifier_groups",
            }
            present_fields = {
                canonical_name
                for source_name, canonical_name in presence_map.items()
                if source_name in record
            }
            if "description" in record:
                parsed["description"] = record.get("description")
            if "category_code" in record:
                parsed["external_category_id"] = record.get("category_code")
            if "category_name" in record:
                parsed["category_name"] = record.get("category_name")
            if "updated_at" in record:
                parsed["source_updated_at"] = record.get("updated_at")

            if "variants" in record:
                parsed["variants"] = _map_variants(record.get("variants"))
            if "modifier_groups" in record:
                parsed["modifier_groups"] = _map_modifier_groups(
                    record.get("modifier_groups")
                )
            parsed["_present_fields"] = present_fields
            return parsed

        return normalize_snapshot(
            partner_type=self.partner_type,
            supported_schema_versions=self.supported_schema_versions,
            schema_version=root.get("schema_version"),
            external_merchant_id=root.get("merchant_id"),
            external_store_id=root.get("store_id"),
            catalog_updated_at=root.get("catalog_updated_at"),
            raw_products=root.get("items"),
            parse_product=parse_product,
            availability_mapping=self.availability_mapping,
            snapshot_factory=self._snapshot_factory,
            envelope_raw=dict(root),
        )


def _map_variants(value: object) -> object:
    if value is None or not isinstance(value, list):
        return value
    output: list[Any] = []
    for variant in value:
        if not isinstance(variant, Mapping):
            output.append(variant)
            continue
        mapped: dict[str, Any] = {
            "external_variant_id": variant.get("variant_id"),
            "name": variant.get("variant_name"),
        }
        if "sku" in variant:
            mapped["sku"] = variant.get("sku")
        if "product_price" in variant:
            mapped["price_override"] = variant.get("product_price")
        elif "variant_price" in variant:
            mapped["price_override"] = variant.get("variant_price")
        if "stock_status" in variant:
            mapped["_availability_value"] = variant.get("stock_status")
        elif "availability" in variant:
            mapped["_availability_value"] = variant.get("availability")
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
        mapped: dict[str, Any] = {
            "external_group_id": group.get("group_id"),
            "name": group.get("group_name"),
        }
        if "required" in group:
            mapped["is_required"] = group.get("required")
        if "min_selections" in group:
            mapped["minimum_selections"] = group.get("min_selections")
        elif "min_select" in group:
            mapped["minimum_selections"] = group.get("min_select")
        if "max_selections" in group:
            mapped["maximum_selections"] = group.get("max_selections")
        elif "max_select" in group:
            mapped["maximum_selections"] = group.get("max_select")

        if "options" in group:
            raw_options = group["options"]
            if raw_options is None or not isinstance(raw_options, list):
                mapped["options"] = raw_options
            else:
                options: list[Any] = []
                for option in raw_options:
                    if not isinstance(option, Mapping):
                        options.append(option)
                        continue
                    option_data: dict[str, Any] = {
                        "external_option_id": option.get("option_id"),
                        "name": option.get("option_name"),
                    }
                    if "price_adjustment" in option:
                        option_data["price_adjustment"] = option.get(
                            "price_adjustment"
                        )
                    if "stock_status" in option:
                        option_data["_availability_value"] = option.get(
                            "stock_status"
                        )
                    elif "availability" in option:
                        option_data["_availability_value"] = option.get(
                            "availability"
                        )
                    options.append(option_data)
                mapped["options"] = options
        output.append(mapped)
    return output
