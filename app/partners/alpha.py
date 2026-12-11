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
        "out_of_stock": "out_of_stock",
        "preorder": "preorder",
        "discontinued": "discontinued",
    }

    def __init__(self, snapshot_factory: Callable[[dict[str, Any]], Any] | None = None) -> None:
        self._snapshot_factory = snapshot_factory

    def normalize(self, payload: object) -> CanonicalCatalogSnapshot:
        root = require_object(payload, self.partner_type)
        if "items" not in root:
            from app.partners.errors import PartnerFailureClassification, PartnerPayloadError

            raise PartnerPayloadError(
                "Alpha catalog response is missing its items array.",
                PartnerFailureClassification.MALFORMED_RESPONSE,
            )

        def parse_product(
            record: Mapping[str, Any],
            issues: list[dict[str, Any]],
            index: int,
        ) -> dict[str, Any]:
            variants = record.get("variants")
            if variants is None:
                variants = []
            elif not isinstance(variants, list):
                issues.append({
                    "code": "malformed_variants",
                    "message": "Alpha variants must be an array.",
                    "record_index": index,
                    "partner_record_id": record.get("product_id"),
                    "field": "variants",
                    "severity": "error",
                    "raw_record": variants,
                })
                variants = []

            normalized_variants: list[dict[str, Any]] = []
            for variant in variants:
                if not isinstance(variant, Mapping):
                    normalized_variants.append(variant)
                    continue
                raw_status = variant.get("stock_status")
                normalized_variants.append({
                    "partner_variant_id": variant.get("variant_id"),
                    "name": variant.get("variant_name"),
                    "price_value": variant.get("product_price"),
                    "currency": variant.get("currency") or record.get("currency"),
                    "availability": self.availability_mapping.get(
                        str(raw_status).lower(), "unknown"
                    ),
                    "present_fields": list(variant.keys()),
                    "raw_record": dict(variant),
                })

            groups = record.get("modifier_groups")
            if groups is None:
                groups = []
            elif not isinstance(groups, list):
                issues.append({
                    "code": "malformed_modifier_groups",
                    "message": "Alpha modifier_groups must be an array.",
                    "record_index": index,
                    "partner_record_id": record.get("product_id"),
                    "field": "modifier_groups",
                    "severity": "error",
                    "raw_record": groups,
                })
                groups = []

            normalized_groups: list[dict[str, Any]] = []
            for group in groups:
                if not isinstance(group, Mapping):
                    normalized_groups.append(group)
                    continue
                option_values = group.get("options")
                if option_values is None:
                    option_values = []
                elif not isinstance(option_values, list):
                    issues.append({
                        "code": "malformed_modifier_options",
                        "message": "Alpha modifier group options must be an array.",
                        "record_index": index,
                        "partner_record_id": record.get("product_id"),
                        "field": "modifier_groups.options",
                        "severity": "error",
                        "raw_record": option_values,
                    })
                    option_values = []
                options: list[dict[str, Any]] = []
                for option in option_values:
                    if not isinstance(option, Mapping):
                        options.append(option)
                        continue
                    options.append({
                        "partner_option_id": option.get("option_id"),
                        "name": option.get("option_name"),
                        "price_adjustment_value": option.get("price_adjustment"),
                        "currency": option.get("currency") or record.get("currency"),
                        "present_fields": list(option.keys()),
                        "raw_record": dict(option),
                    })
                normalized_groups.append({
                    "partner_group_id": group.get("group_id"),
                    "name": group.get("group_name"),
                    "required": group.get("required", False),
                    "min_selections": group.get("min_selections"),
                    "max_selections": group.get("max_selections"),
                    "options": options,
                    "present_fields": list(group.keys()),
                    "raw_record": dict(group),
                })

            return {
                "partner_product_id": record.get("product_id"),
                "name": record.get("product_name"),
                "description": record.get("description"),
                "price_value": record.get("product_price"),
                "currency": record.get("currency"),
                "availability_value": record.get("stock_status"),
                "category_code": record.get("category_code"),
                "category_name": record.get("category_name"),
                "updated_at": record.get("updated_at"),
                "present_fields": list(record.keys()),
                "raw_record": dict(record),
                "variants": normalized_variants,
                "modifier_groups": normalized_groups,
            }

        return normalize_snapshot(
            partner_type=self.partner_type,
            supported_schema_versions=self.supported_schema_versions,
            schema_version=root.get("schema_version"),
            merchant_id=root.get("merchant_id"),
            store_id=root.get("store_id"),
            catalog_updated_at=root.get("catalog_updated_at"),
            raw_products=root.get("items"),
            parse_product=parse_product,
            availability_mapping=self.availability_mapping,
            snapshot_factory=self._snapshot_factory,
            envelope_raw=dict(root),
        )
