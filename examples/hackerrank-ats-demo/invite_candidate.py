"""Invite an ATS candidate to a HackerRank assessment and link the records.

Preview is the default. Pass --confirm to create the HackerRank invitation.
Candidate email delivery remains disabled unless --send-email is also passed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

import httpx

from hackerrank_client import HackerRankAPIError, HackerRankClient


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test-id", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--name")
    parser.add_argument("--ats-application-id", required=True)
    parser.add_argument(
        "--result-url",
        help="HTTPS endpoint that should receive the result when HackerRank's report is ready.",
    )
    parser.add_argument(
        "--accept-result-updates",
        action="store_true",
        help="Also receive later changes to the assessment result.",
    )
    parser.add_argument("--send-email", action="store_true")
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Actually create the HackerRank invitation and save ATS metadata.",
    )
    args = parser.parse_args()

    if args.accept_result_updates and not args.result_url:
        parser.error("--accept-result-updates requires --result-url")
    if args.result_url and not args.result_url.startswith("https://"):
        parser.error("--result-url must use HTTPS")

    webhook_authentication: dict[str, Any] | None = None
    callback_token = os.environ.get("HACKERRANK_WEBHOOK_TOKEN")
    callback_username = os.environ.get("HACKERRANK_WEBHOOK_USERNAME")
    callback_password = os.environ.get("HACKERRANK_WEBHOOK_PASSWORD")
    if callback_token:
        webhook_authentication = {
            "type": "bearer_token",
            "data": {"token": callback_token},
        }
    elif callback_username and callback_password:
        webhook_authentication = {
            "type": "basic_auth",
            "data": {"username": callback_username, "password": callback_password},
        }
    elif callback_username or callback_password:
        parser.error("Set both HACKERRANK_WEBHOOK_USERNAME and HACKERRANK_WEBHOOK_PASSWORD.")

    if args.confirm and args.result_url and not webhook_authentication:
        parser.error("Set HACKERRANK_WEBHOOK_TOKEN or both HACKERRANK_WEBHOOK_USERNAME and HACKERRANK_WEBHOOK_PASSWORD before creating a callback-enabled invitation.")

    plan: dict[str, Any] = {
        "action": "invite_candidate",
        "test_id": args.test_id,
        "email": args.email,
        "full_name": args.name,
        "send_email": args.send_email,
        "invite_metadata": {"ats_application_id": args.ats_application_id},
        "test_result_url": args.result_url,
        "accept_result_updates": args.accept_result_updates if args.result_url else None,
        "webhook_authentication": (
            {"type": webhook_authentication["type"], "data": "<configured secret omitted>"}
            if webhook_authentication else None
        ),
    }
    if not args.confirm:
        print(json.dumps({"mode": "preview", "planned_request": plan}, sort_keys=True))
        print("Pass --confirm to create the invitation.", file=sys.stderr)
        return 0

    api_key = os.environ.get("HACKERRANK_API_KEY")
    client_id = os.environ.get("HACKERRANK_CLIENT_ID")
    client_secret = os.environ.get("HACKERRANK_CLIENT_SECRET")
    if not api_key and not (client_id and client_secret):
        print(
            "Set HACKERRANK_API_KEY or both HACKERRANK_CLIENT_ID and HACKERRANK_CLIENT_SECRET.",
            file=sys.stderr,
        )
        return 2

    try:
        with HackerRankClient(
            api_key=api_key,
            client_id=client_id,
            client_secret=client_secret,
        ) as client:
            invitation = client.invite_candidate(
                args.test_id,
                email=args.email,
                full_name=args.name,
                send_email=args.send_email,
            )
            candidate_id = str(invitation["id"])
            try:
                linked = client.update_test_candidate(
                    args.test_id,
                    candidate_id,
                    invite_metadata={"ats_application_id": args.ats_application_id},
                    test_result_url=args.result_url,
                    accept_result_updates=args.accept_result_updates if args.result_url else None,
                    webhook_authentication=webhook_authentication if args.result_url else None,
                )
            except (HackerRankAPIError, httpx.HTTPError, ValueError, KeyError) as exc:
                print(
                    json.dumps(
                        {
                            "status": "invited_but_ats_link_failed",
                            "candidate_id": candidate_id,
                            "error": str(exc),
                        },
                        sort_keys=True,
                    ),
                    file=sys.stderr,
                )
                return 1

            print(
                json.dumps(
                    {
                        "status": "invited_and_linked",
                        "candidate_id": candidate_id,
                        "ats_application_id": args.ats_application_id,
                        "test_link": invitation.get("test_link"),
                        "metadata_saved": linked.get("invite_metadata"),
                    },
                    sort_keys=True,
                )
            )
    except (HackerRankAPIError, httpx.HTTPError, OSError, ValueError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
