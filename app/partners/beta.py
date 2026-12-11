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
        "unavailable": "out_of_stock",
        "sold_out": "out_of_stock",
        "backorder": "preorder",
        "retired": "discontinued",
    }

    def __init__(self, snapshot_factory: Callable[[dict[str, Any]], Any] | None = None) -> None:
        self._snapshot_factory = snapshot_factory

    def normalize(self, payload: object) -> CanonicalCatalogSnapshot:
        root = require_object(payload, self.partner_type)
        merchant = root.get("merchant")
        location = root.get("location")
        catalog = root.get("catalog")
        if not isinstance(merchant, Mapping):
            from app.partners.errors import PartnerFailureClassification, PartnerPayloadError

            raise PartnerPayloadError(
                "Beta catalog response must contain a merchant object.",
                PartnerFailureClassification.MALFORMED_RESPONSE,
            )
        if not isinstance(location, Mapping):
            from app.partners.errors import PartnerFailureClassification, PartnerPayloadError

            raise PartnerPayloadError(
                "Beta catalog response must contain a location object.",
                PartnerFailureClassification.MALFORMED_RESPONSE,
            )
        if not isinstance(catalog, Mapping):
            from app.partners.errors import PartnerFailureClassification, PartnerPayloadError

            raise PartnerPayloadError(
                "Beta catalog response must contain a catalog object.",
                PartnerFailureClassification.MALFORMED_RESPONSE,
            )

        def parse_product(
            record: Mapping[str, Any],
            issues: list[dict[str, Any]],
            index: int,
        ) -> dict[str, Any]:
            item = record.get("item")
            amount = record.get("amount")
            availability = record.get("availability")
            taxonomy = record.get("taxonomy")
            item = item if isinstance(item, Mapping) else {}
            amount = amount if isinstance(amount, Mapping) else {}
            availability = availability if isinstance(availability, Mapping) else {}
            taxonomy = taxonomy if isinstance(taxonomy, Mapping) else {}
            default_currency = amount.get("currency") or location.get("currency")

            variants = record.get("variants")
            if variants is None:
                variants = []
            elif not isinstance(variants, list):
                issues.append({
                    "code": "malformed_variants",
                    "message": "Beta variants must be an array.",
                    "record_index": index,
                    "partner_record_id": item.get("sku"),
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
                identity = variant.get("variant")
                variant_amount = variant.get("amount")
                variant_availability = variant.get("availability")
                identity = identity if isinstance(identity, Mapping) else {}
                variant_amount = variant_amount if isinstance(variant_amount, Mapping) else {}
                variant_availability = (
                    variant_availability if isinstance(variant_availability, Mapping) else {}
                )
                normalized_variants.append({
                    "partner_variant_id": identity.get("sku"),
                    "name": identity.get("label"),
                    "price_value": variant_amount.get("value"),
                    "currency": variant_amount.get("currency") or default_currency,
                    "availability": self.availability_mapping.get(
                        str(variant_availability.get("state", "")).lower(), "unknown"
                    ),
                    "present_fields": [
                        *variant.keys(),
                        *[f"variant.{key}" for key in identity],
                        *[f"amount.{key}" for key in variant_amount],
                        *[f"availability.{key}" for key in variant_availability],
                    ],
                    "raw_record": dict(variant),
                })

            groups = record.get("modifier_sets")
            if groups is None:
                groups = []
            elif not isinstance(groups, list):
                issues.append({
                    "code": "malformed_modifier_groups",
                    "message": "Beta modifier_sets must be an array.",
                    "record_index": index,
                    "partner_record_id": item.get("sku"),
                    "field": "modifier_sets",
                    "severity": "error",
                    "raw_record": groups,
                })
                groups = []
            normalized_groups: list[dict[str, Any]] = []
            for group in groups:
                if not isinstance(group, Mapping):
                    normalized_groups.append(group)
                    continue
                selection = group.get("selection")
                selection = selection if isinstance(selection, Mapping) else {}
                choices = group.get("choices")
                if choices is None:
                    choices = []
                elif not isinstance(choices, list):
                    issues.append({
                        "code": "malformed_modifier_options",
                        "message": "Beta modifier-set choices must be an array.",
                        "record_index": index,
                        "partner_record_id": item.get("sku"),
                        "field": "modifier_sets.choices",
                        "severity": "error",
                        "raw_record": choices,
                    })
                    choices = []
                options: list[dict[str, Any]] = []
                for choice in choices:
                    if not isinstance(choice, Mapping):
                        options.append(choice)
                        continue
                    option = choice.get("option")
                    surcharge = choice.get("surcharge")
                    option = option if isinstance(option, Mapping) else {}
                    surcharge = surcharge if isinstance(surcharge, Mapping) else {}
                    options.append({
                        "partner_option_id": option.get("code"),
                        "name": option.get("label"),
                        "price_adjustment_value": surcharge.get("value", "0"),
                        "currency": surcharge.get("currency") or default_currency,
                        "present_fields": [
                            *choice.keys(),
                            *[f"option.{key}" for key in option],
                            *[f"surcharge.{key}" for key in surcharge],
                        ],
                        "raw_record": dict(choice),
                    })
                normalized_groups.append({
                    "partner_group_id": selection.get("code"),
                    "name": selection.get("label"),
                    "required": selection.get("required", False),
                    "min_selections": selection.get("min"),
                    "max_selections": selection.get("max"),
                    "options": options,
                    "present_fields": [
                        *group.keys(),
                        *[f"selection.{key}" for key in selection],
                    ],
                    "raw_record": dict(group),
                })

            return {
                "partner_product_id": item.get("sku"),
                "name": item.get("label"),
                "description": item.get("details"),
                "price_value": amount.get("value"),
                "currency": default_currency,
                "availability_value": availability.get("state"),
                "category_code": taxonomy.get("code"),
                "category_name": taxonomy.get("label"),
                "updated_at": record.get("updated"),
                "present_fields": [
                    *record.keys(),
                    *[f"item.{key}" for key in item],
                    *[f"amount.{key}" for key in amount],
                    *[f"availability.{key}" for key in availability],
                    *[f"taxonomy.{key}" for key in taxonomy],
                ],
                "raw_record": dict(record),
                "variants": normalized_variants,
                "modifier_groups": normalized_groups,
            }

        products = catalog.get("products")
        return normalize_snapshot(
            partner_type=self.partner_type,
            supported_schema_versions=self.supported_schema_versions,
            schema_version=catalog.get("version"),
            merchant_id=merchant.get("id"),
            store_id=location.get("id"),
            catalog_updated_at=catalog.get("updated_at"),
            raw_products=products,
            parse_product=parse_product,
            availability_mapping=self.availability_mapping,
            snapshot_factory=self._snapshot_factory,
            envelope_raw=dict(root),
        )
