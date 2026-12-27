"""Publish a sample HackerRank assessment event to IntegrationHub."""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
import uuid


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-id", required=True)
    parser.add_argument("--candidate-email", required=True)
    parser.add_argument("--candidate-name", default=None)
    parser.add_argument("--assessment-id", required=True)
    parser.add_argument("--status", choices=("completed", "expired", "invited"), default="completed")
    parser.add_argument("--score", type=float, default=82.5)
    parser.add_argument("--idempotency-key", default=None)
    args = parser.parse_args()

    base_url = os.environ.get("INTEGRATIONHUB_URL", "http://localhost:8000").rstrip("/")
    api_key = os.environ.get("INTEGRATIONHUB_API_KEY")
    if not api_key:
        print("Set INTEGRATIONHUB_API_KEY to an IntegrationHub integration API key.", file=sys.stderr)
        return 2

    payload = {
        "event_type": "assessment.result",
        "payload": {
            "candidate_id": args.candidate_id,
            "candidate_email": args.candidate_email,
            "candidate_name": args.candidate_name,
            "assessment_id": args.assessment_id,
            "assessment_status": args.status,
            "score": args.score,
        },
    }
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    request = urllib.request.Request(
        f"{base_url}/api/v1/events/trigger",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-API-Key": api_key,
            "Idempotency-Key": args.idempotency_key or str(uuid.uuid4()),
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            result = json.loads(response.read())
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0
    except urllib.error.HTTPError as exc:
        print(f"IntegrationHub returned HTTP {exc.code}: {exc.read().decode(errors='replace')}", file=sys.stderr)
    except (urllib.error.URLError, TimeoutError) as exc:
        print(f"Could not reach IntegrationHub: {exc}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
