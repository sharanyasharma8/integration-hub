"""
Import every model here so that a single `import app.models` (used by
alembic/env.py) registers the full schema on Base.metadata. Without
this, Alembic's autogenerate would silently miss any model that
hadn't been imported somewhere in the call chain yet.
"""

from app.models.api_key import APIKey  # noqa: F401
from app.models.integration import Integration  # noqa: F401
from app.models.refresh_token import RefreshToken  # noqa: F401
from app.models.user import User  # noqa: F401
from app.models.webhook import Webhook  # noqa: F401
from app.models.webhook_delivery import WebhookDelivery  # noqa: F401
