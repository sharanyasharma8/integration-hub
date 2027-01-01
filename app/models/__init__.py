"""
Import every model here so that a single `import app.models` (used by
alembic/env.py) registers the full schema on Base.metadata.
"""

from app.models.api_key import APIKey  # noqa: F401
from app.models.catalog import (  # noqa: F401
    CatalogCategory,
    CatalogProduct,
    ModifierGroup,
    ModifierOption,
    ProductVariant,
)
from app.models.catalog_connection import CatalogConnection  # noqa: F401
from app.models.catalog_ingestion import CatalogIngestionRecord, CatalogIngestionRun  # noqa: F401
from app.models.device_telemetry import DeviceTelemetryReport  # noqa: F401
from app.models.integration import Integration  # noqa: F401
from app.models.merchant import Merchant  # noqa: F401
from app.models.refresh_token import RefreshToken  # noqa: F401
from app.models.store import Store  # noqa: F401
from app.models.user import User  # noqa: F401
from app.models.webhook import Webhook  # noqa: F401
from app.models.webhook_delivery import WebhookDelivery  # noqa: F401
