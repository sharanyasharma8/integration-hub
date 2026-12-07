"""Exercise the payload-byte migration against real pre-migration rows.

CI invokes this script in two stages: seed at Alembic revision 0003, then
verify after upgrading to head. It deliberately seeds 501 deliveries so the
migration's 500-row backfill batch boundary is crossed.
"""
import json
import os
import sys
from sqlalchemy import create_engine, text

USER_ID = "00000000-0000-4000-8000-000000000041"
INTEGRATION_ID = "00000000-0000-4000-8000-000000000042"
WEBHOOK_ID = "00000000-0000-4000-8000-000000000043"
DELIVERY_COUNT = 501


def _engine():
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is required")
    return create_engine(database_url, pool_pre_ping=True)


def _payload(sequence: int) -> dict:
    return {
        "event": "migration.backfill",
        "sequence": sequence,
        "metadata": {"region": "東京", "batch": "ci"},
    }


def seed() -> None:
    engine = _engine()
    try:
        with engine.begin() as connection:
            # Keep the script safe to rerun in a disposable CI database.
            connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": USER_ID})
            connection.execute(
                text(
                    "INSERT INTO users (id, email, hashed_password, full_name) "
                    "VALUES (:id, :email, :password, :name)"
                ),
                {
                    "id": USER_ID,
                    "email": "payload-backfill-ci@example.test",
                    "password": "ci-only-not-a-real-password",
                    "name": "Payload backfill CI",
                },
            )
            connection.execute(
                text("INSERT INTO integrations (id, owner_id, name) VALUES (:id, :owner, :name)"),
                {"id": INTEGRATION_ID, "owner": USER_ID, "name": "Payload migration CI"},
            )
            connection.execute(
                text(
                    "INSERT INTO webhooks "
                    "(id, integration_id, target_url, event_type, signing_secret) "
                    "VALUES (:id, :integration, :url, :event_type, :secret)"
                ),
                {
                    "id": WEBHOOK_ID,
                    "integration": INTEGRATION_ID,
                    "url": "https://migration.example.test/webhook",
                    "event_type": "migration.backfill",
                    "secret": "ci-only-secret",
                },
            )
            rows = [
                {
                    "id": f"10000000-0000-4000-8000-{sequence:012d}",
                    "event_id": f"20000000-0000-4000-8000-{sequence:012d}",
                    "webhook_id": WEBHOOK_ID,
                    "event_type": "migration.backfill",
                    "payload": json.dumps(_payload(sequence)),
                }
                for sequence in range(1, DELIVERY_COUNT + 1)
            ]
            connection.execute(
                text(
                    "INSERT INTO webhook_deliveries "
                    "(id, event_id, webhook_id, event_type, payload) "
                    "VALUES (:id, :event_id, :webhook_id, :event_type, CAST(:payload AS JSONB))"
                ),
                rows,
            )
    finally:
        engine.dispose()
    print(f"Seeded {DELIVERY_COUNT} delivery rows at schema revision 0003.")


def verify() -> None:
    engine = _engine()
    try:
        with engine.begin() as connection:
            rows = connection.execute(
                text(
                    "SELECT payload, payload_body, payload_format_version "
                    "FROM webhook_deliveries WHERE webhook_id = :webhook_id"
                ),
                {"webhook_id": WEBHOOK_ID},
            ).mappings().all()

            if len(rows) != DELIVERY_COUNT:
                raise AssertionError(f"Expected {DELIVERY_COUNT} backfilled rows, found {len(rows)}.")

            for row in rows:
                sequence = row["payload"]["sequence"]
                expected = json.dumps(
                    _payload(sequence),
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=True,
                    allow_nan=False,
                ).encode("utf-8")
                actual = bytes(row["payload_body"])
                if actual != expected:
                    raise AssertionError(f"Delivery {sequence} payload bytes do not match version 1.")
                if row["payload_format_version"] != 1:
                    raise AssertionError(f"Delivery {sequence} has unexpected payload format version.")

            connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": USER_ID})
    finally:
        engine.dispose()
    print(
        f"Verified {DELIVERY_COUNT} exact payload-byte backfills, including a second "
        "batch after the 500-row boundary; test rows removed."
    )


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in {"seed", "verify"}:
        raise SystemExit("Usage: python scripts/verify_payload_backfill.py seed|verify")
    if sys.argv[1] == "seed":
        seed()
    else:
        verify()
