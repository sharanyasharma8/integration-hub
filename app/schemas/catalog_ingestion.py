"""HTTP DTOs for catalog connection configuration and ingestion operations."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class CatalogConnectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    merchant_id: uuid.UUID
    store_id: uuid.UUID
    partner_type: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_-]*$")
    is_enabled: bool = True


class CatalogConnectionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    integration_id: uuid.UUID
    merchant_id: uuid.UUID
    store_id: uuid.UUID
    partner_type: str
    partner_schema_version: str
    is_enabled: bool
    last_sync_at: datetime | None
    last_successful_sync_at: datetime | None
    created_at: datetime
    updated_at: datetime
    external_merchant_id: str | None = None
    external_store_id: str | None = None


class CatalogSyncResponse(BaseModel):
    id: uuid.UUID
    integration_id: uuid.UUID
    partner_schema_version: str
    status: str
    payload_hash: str
    started_at: datetime
    completed_at: datetime | None
    received_record_count: int
    successful_record_count: int
    rejected_record_count: int
    skipped_record_count: int
    failed_record_count: int
    replay_of_run_id: uuid.UUID | None = None
    error_info: dict[str, Any] | None = None
    reused: bool = False


class CatalogProductResponse(BaseModel):
    id: uuid.UUID
    integration_id: uuid.UUID
    store_id: uuid.UUID
    external_product_id: str
    name: str
    description: str | None
    price_amount: Decimal
    currency_code: str
    availability_status: str
    category_id: uuid.UUID | None
    source_updated_at: datetime | None
    content_hash: str
    variants: list[dict[str, Any]] = Field(default_factory=list)
    modifier_groups: list[dict[str, Any]] = Field(default_factory=list)


class CatalogIngestionRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    run_id: uuid.UUID
    record_index: int
    external_product_id: str | None
    outcome_status: str
    validation_errors: list[dict[str, Any]]
    processing_started_at: datetime | None
    processing_completed_at: datetime | None
    created_at: datetime


class CatalogIngestionDetailResponse(CatalogSyncResponse):
    records: list[CatalogIngestionRecordResponse] = Field(default_factory=list)


class CatalogQuarantineItem(BaseModel):
    run_id: uuid.UUID
    record_index: int
    external_product_id: str | None
    outcome_status: str
    error_codes: list[str]
    validation_errors: list[dict[str, Any]]
    processing_started_at: datetime | None
    processing_completed_at: datetime | None
    created_at: datetime


class CatalogHealthResponse(BaseModel):
    integration_id: uuid.UUID
    configured: bool
    partner_type: str | None
    last_sync_at: datetime | None
    last_successful_sync_at: datetime | None
    last_run_status: str | None
    products_count: int
    runs_last_24_hours: int
    rejected_records_last_24_hours: int
    unmapped_categories_count: int
