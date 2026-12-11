#!/usr/bin/env python3
"""Create deterministic local catalog demo rows for an already authenticated owner.

This script is deliberately explicit and manual. It is not imported by the API,
worker or migration lifecycle and refuses to run in production.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from app.core.config import settings  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402
from app.models.merchant import Merchant  # noqa: E402
from app.models.store import Store  # noqa: E402


DEMO_INTEGRATION_NAME = "IntegrationHub Catalog Demo"
DEMO_INTEGRATION_DESCRIPTION = "Local-only simulated catalog partner demo data."

PARTNER_IDENTITIES = {
    "alpha": {
        "external_merchant_id": "merchant-alpha-01",
        "external_store_id": "store-alpha-01",
        "merchant_name": "IntegrationHub Alpha Demo Merchant",
        "store_name": "IntegrationHub Alpha Demo Store",
    },
    "beta": {
        "external_merchant_id": "merchant-beta-01",
        "external_store_id": "store-beta-01",
        "merchant_name": "IntegrationHub Beta Demo Merchant",
        "store_name": "IntegrationHub Beta Demo Store",
    },
}


def _validate_local_api_url(api_url: str) -> str:
    """Validate the local API origin before sending an owner's bearer token."""
    if not isinstance(api_url, str) or not api_url.strip():
        raise ValueError("A local IntegrationHub API URL is required.")
    try:
        parsed = urlsplit(api_url.strip())
        hostname = parsed.hostname
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("The demo API URL is malformed.") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise ValueError(
            "The demo setup only accepts a loopback HTTP(S) origin without credentials, path, query or fragment."
        )
    normalized_host = hostname.lower().rstrip(".")
    is_loopback_name = normalized_host == "localhost"
    try:
        is_loopback_ip = ipaddress.ip_address(normalized_host).is_loopback
    except ValueError:
        is_loopback_ip = False
    if not (is_loopback_name or is_loopback_ip):
        raise ValueError(
            "The demo setup refuses non-loopback API hosts so the owner's bearer token cannot be sent to a remote server."
        )
    return parsed.geturl().rstrip("/")


def _authenticated_user(
    client: httpx.Client,
    api_prefix: str,
    access_token: str,
) -> dict[str, Any]:
    response = client.get(
        f"{api_prefix}/auth/me",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    response.raise_for_status()
    user = response.json()
    if not user.get("id"):
        raise RuntimeError("The authenticated-user response did not include an ID.")
    return user


def _get_or_create_integration(
    client: httpx.Client,
    api_prefix: str,
    access_token: str,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {access_token}"}
    response = client.get(
        f"{api_prefix}/integrations",
        params={"limit": 100, "offset": 0},
        headers=headers,
    )
    response.raise_for_status()
    integrations = response.json().get("items", [])
    existing = next(
        (
            integration
            for integration in integrations
            if integration.get("name") == DEMO_INTEGRATION_NAME
        ),
        None,
    )
    if existing is not None:
        return existing

    response = client.post(
        f"{api_prefix}/integrations",
        headers=headers,
        json={
            "name": DEMO_INTEGRATION_NAME,
            "description": DEMO_INTEGRATION_DESCRIPTION,
        },
    )
    response.raise_for_status()
    return response.json()


def _get_or_create_merchant_and_store(
    *,
    owner_id: str,
    partner_type: str,
) -> tuple[str, str]:
    identity = PARTNER_IDENTITIES[partner_type]
    db = SessionLocal()
    try:
        merchant = db.scalar(
            select(Merchant).where(
                Merchant.owner_id == owner_id,
                Merchant.external_merchant_id == identity["external_merchant_id"],
            )
        )
        if merchant is None:
            merchant = Merchant(
                owner_id=owner_id,
                external_merchant_id=identity["external_merchant_id"],
                name=identity["merchant_name"],
            )
            db.add(merchant)
            db.flush()

        store = db.scalar(
            select(Store).where(
                Store.merchant_id == merchant.id,
                Store.external_store_id == identity["external_store_id"],
            )
        )
        if store is None:
            store = Store(
                merchant_id=merchant.id,
                external_store_id=identity["external_store_id"],
                name=identity["store_name"],
                currency_code="INR",
                is_active=True,
            )
            db.add(store)
        else:
            store.name = identity["store_name"]
            store.currency_code = "INR"
            store.is_active = True

        db.commit()
        db.refresh(merchant)
        db.refresh(store)
        # Return scalar IDs only; the Session is closed below.
        return str(merchant.id), str(store.id)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def setup_demo_catalog(
    *,
    api_url: str,
    access_token: str,
    partner_type: str,
) -> dict[str, Any]:
    if settings.ENVIRONMENT.strip().lower() == "production" or settings.is_production:
        raise RuntimeError(
            "Local catalog demo setup is disabled when ENVIRONMENT=production."
        )
    if partner_type not in PARTNER_IDENTITIES:
        raise ValueError("partner_type must be alpha or beta.")
    if not access_token or not access_token.strip():
        raise ValueError(
            "Supply an existing owner's access token with "
            "INTEGRATIONHUB_ACCESS_TOKEN or --access-token."
        )

    api_prefix = "/api/v1"
    base_url = _validate_local_api_url(api_url)
    timeout = httpx.Timeout(10.0, connect=3.0)
    with httpx.Client(
        base_url=base_url,
        timeout=timeout,
        follow_redirects=False,
        trust_env=False,
    ) as client:
        user = _authenticated_user(client, api_prefix, access_token)
        integration = _get_or_create_integration(client, api_prefix, access_token)

    merchant_id, store_id = _get_or_create_merchant_and_store(
        owner_id=str(user["id"]),
        partner_type=partner_type,
    )
    identity = PARTNER_IDENTITIES[partner_type]
    return {
        "owner": {"id": user["id"], "email": user.get("email")},
        "integration": {
            "id": integration["id"],
            "name": DEMO_INTEGRATION_NAME,
        },
        "partner_type": partner_type,
        "merchant": {
            "id": merchant_id,
            "external_merchant_id": identity["external_merchant_id"],
        },
        "store": {
            "id": store_id,
            "external_store_id": identity["external_store_id"],
        },
        "catalog_connection_request": {
            "merchant_id": merchant_id,
            "store_id": store_id,
            "partner_type": partner_type,
            "is_enabled": True,
        },
        "simulator_endpoint": (
            f"{base_url}/demo/partners/{partner_type}/catalog"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create or reuse deterministic local catalog demo records."
    )
    parser.add_argument(
        "--api-url",
        default=os.getenv("INTEGRATIONHUB_API_URL", "http://127.0.0.1:8000"),
        help="Local IntegrationHub API base URL (default: http://127.0.0.1:8000).",
    )
    parser.add_argument(
        "--partner-type",
        choices=tuple(PARTNER_IDENTITIES),
        default="alpha",
        help="Partner fixture identity to prepare (default: alpha).",
    )
    parser.add_argument(
        "--access-token",
        default=os.getenv("INTEGRATIONHUB_ACCESS_TOKEN", ""),
        help="Existing owner's JWT access token; preferably use the environment variable.",
    )
    args = parser.parse_args()

    try:
        result = setup_demo_catalog(
            api_url=args.api_url,
            access_token=args.access_token,
            partner_type=args.partner_type,
        )
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        print(f"Demo setup failed: {exc}", file=sys.stderr)
        if isinstance(exc, httpx.HTTPStatusError):
            print(exc.response.text, file=sys.stderr)
        return 1

    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
