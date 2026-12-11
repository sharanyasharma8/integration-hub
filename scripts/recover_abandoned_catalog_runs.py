#!/usr/bin/env python3
"""Recover catalog ingestion runs whose database execution leases expired."""

from __future__ import annotations

import argparse
import json
import logging
import sys

from app.services.catalog_ingestion_recovery import (
    recover_abandoned_catalog_runs_with_session,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Mark expired catalog ingestion runs failed and reconcile audit rows. "
            "This command never retries partner requests."
        )
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=100,
        help="Maximum expired runs to recover in one transaction (1-1000).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List eligible expired runs without changing database state.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        results = recover_abandoned_catalog_runs_with_session(
            limit=args.limit,
            dry_run=args.dry_run,
        )
    except Exception:
        logging.exception("Catalog abandoned-run recovery failed.")
        return 1

    print(
        json.dumps(
            {
                "dry_run": args.dry_run,
                "eligible_or_recovered_count": len(results),
                "runs": results,
                "partner_retry_issued": False,
                "completion_outbox_emitted": False,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
