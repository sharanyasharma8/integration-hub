"""Versioned partner-neutral catalog DTOs shared by catalog adapters and ingestion.

Presence semantics
------------------
CanonicalProduct.present_fields is authoritative and must be populated by the
partner adapter from keys actually present in the source record. Values alone
must never be used to infer presence. A mutable field absent from present_fields
was omitted by the partner and must be left unchanged. A field listed in
present_fields with value None was explicitly cleared. A field listed with an
empty list was explicitly supplied as an empty collection and can clear the
existing collection.

Whole-response shape errors fail CanonicalCatalogSnapshot validation. An
individual bad partner record is retained in CanonicalCatalogRecord.raw_payload
with product=None and one or more adapter_errors, allowing ingestion to
quarantine that record without rejecting the full response.
"""
from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CatalogContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CanonicalVariant(CatalogContractModel):
    external_variant_id: str = Field(min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=255)
    sku: str | None = Field(default=None, max_length=128)
    price_override: Decimal | None = Field(default=None, ge=0)
    availability: bool | None = None


class CanonicalModifierOption(CatalogContractModel):
    external_option_id: str = Field(min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=255)
    price_adjustment: Decimal = Field(default=Decimal("0.00"))
    availability: bool | None = None


class CanonicalModifierGroup(CatalogContractModel):
    external_group_id: str = Field(min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=255)
    minimum_selections: int = Field(default=0, ge=0)
    maximum_selections: int = Field(default=1, ge=0)
    is_required: bool = False
    options: list[CanonicalModifierOption] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_selection_range(self) -> "CanonicalModifierGroup":
        if self.maximum_selections < self.minimum_selections:
            raise ValueError("maximum_selections must be >= minimum_selections")
        return self


class CanonicalProduct(CatalogContractModel):
    external_product_id: str = Field(min_length=1, max_length=255)
    product_name: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = None
    price_amount: Decimal | None = Field(default=None, ge=0)
    currency_code: str | None = Field(default=None, min_length=3, max_length=3)
    availability_status: str | None = Field(default=None, min_length=1, max_length=32)
    external_category_id: str | None = Field(default=None, max_length=255)
    category_name: str | None = Field(default=None, max_length=255)
    source_updated_at: datetime | None = None
    variants: list[CanonicalVariant] | None = None
    modifier_groups: list[CanonicalModifierGroup] | None = None
    present_fields: set[str]

    _PATCHABLE_FIELDS: ClassVar[frozenset[str]] = frozenset(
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

    @field_validator("present_fields")
    @classmethod
    def validate_present_fields(cls, value: set[str]) -> set[str]:
        unknown = value - cls._PATCHABLE_FIELDS
        if unknown:
            names = ", ".join(sorted(unknown))
            raise ValueError(f"present_fields contains unsupported fields: {names}")
        return value

    @model_validator(mode="after")
    def validate_patch_presence(self) -> "CanonicalProduct":
        provided_fields = self.model_fields_set & self._PATCHABLE_FIELDS
        if provided_fields != self.present_fields:
            missing = sorted(self.present_fields - provided_fields)
            undeclared = sorted(provided_fields - self.present_fields)
            details = []
            if missing:
                details.append(f"declared but not supplied: {', '.join(missing)}")
            if undeclared:
                details.append(f"supplied but not declared: {', '.join(undeclared)}")
            raise ValueError("present_fields does not match supplied fields (" + "; ".join(details) + ")")

        non_nullable_fields = {
            "product_name",
            "price_amount",
            "currency_code",
            "availability_status",
        }
        cleared_non_nullable = [
            name for name in sorted(self.present_fields)
            if name in non_nullable_fields and getattr(self, name) is None
        ]
        if cleared_non_nullable:
            raise ValueError(
                "these supplied fields cannot be cleared because their database "
                f"columns are required: {', '.join(cleared_non_nullable)}"
            )
        return self


class CanonicalAdapterError(CatalogContractModel):
    code: str = Field(min_length=1, max_length=100)
    message: str = Field(min_length=1)
    field: str | None = Field(default=None, max_length=255)


class CanonicalCatalogRecord(CatalogContractModel):
    record_index: int = Field(ge=0)
    raw_payload: Any
    product: CanonicalProduct | None = None
    adapter_errors: list[CanonicalAdapterError] = Field(default_factory=list)


class CanonicalCatalogSnapshot(CatalogContractModel):
    schema_version: str = Field(min_length=1, max_length=64)
    external_merchant_id: str = Field(min_length=1, max_length=255)
    external_store_id: str = Field(min_length=1, max_length=255)
    catalog_updated_at: datetime | None = None
    records: list[CanonicalCatalogRecord]
