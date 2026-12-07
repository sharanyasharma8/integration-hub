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
LEGACY_DELIVERY_ID = "10000000-0000-4000-8000-000000000502"
LEGACY_EVENT_ID = "20000000-0000-4000-8000-000000000502"
LEGACY_PAYLOAD = {"event": "legacy.insert", "region": "東京", "amount": 7}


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
    """Seed 501 rows using the pre-expansion schema at revision 0003."""
    engine = _engine()
    try:
        with engine.begin() as connection:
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


def seed_legacy_writer() -> None:
    """Simulate an old API INSERT after the expand migration has committed."""
    engine = _engine()
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO webhook_deliveries "
                    "(id, event_id, webhook_id, event_type, payload) "
                    "VALUES (:id, :event_id, :webhook_id, :event_type, CAST(:payload AS JSONB))"
                ),
                {
                    "id": LEGACY_DELIVERY_ID,
                    "event_id": LEGACY_EVENT_ID,
                    "webhook_id": WEBHOOK_ID,
                    "event_type": "migration.legacy_writer",
                    "payload": json.dumps(LEGACY_PAYLOAD),
                },
            )
            row = connection.execute(
                text(
                    "SELECT payload_body, payload_format_version "
                    "FROM webhook_deliveries WHERE id = :id"
                ),
                {"id": LEGACY_DELIVERY_ID},
            ).mappings().one()
            expected = connection.execute(
                text(
                    "SELECT convert_to(payload::text, 'UTF8') "
                    "FROM webhook_deliveries WHERE id = :id"
                ),
                {"id": LEGACY_DELIVERY_ID},
            ).scalar_one()
            if bytes(row["payload_body"]) != bytes(expected) or row["payload_format_version"] != 2:
                raise AssertionError("Legacy writer compatibility trigger did not persist format 2 bytes.")
    finally:
        engine.dispose()
    print("Verified old-schema API insert is captured as payload format 2.")


def verify() -> None:
    engine = _engine()
    try:
        with engine.begin() as connection:
            rows = connection.execute(
                text(
                    "SELECT id, payload, payload_body, payload_format_version "
                    "FROM webhook_deliveries WHERE webhook_id = :webhook_id"
                ),
                {"webhook_id": WEBHOOK_ID},
            ).mappings().all()

            if len(rows) != DELIVERY_COUNT + 1:
                raise AssertionError(
                    f"Expected {DELIVERY_COUNT + 1} rows including the legacy insert, found {len(rows)}."
                )

            for row in rows:
                if str(row["id"]) == LEGACY_DELIVERY_ID:
                    expected = connection.execute(
                        text("SELECT convert_to(payload::text, 'UTF8') FROM webhook_deliveries WHERE id = :id"),
                        {"id": LEGACY_DELIVERY_ID},
                    ).scalar_one()
                    if bytes(row["payload_body"]) != bytes(expected):
                        raise AssertionError("Legacy version-2 bytes changed during the backfill.")
                    if row["payload_format_version"] != 2:
                        raise AssertionError("Legacy insert did not retain payload format version 2.")
                    continue

                sequence = row["payload"]["sequence"]
                expected = json.dumps(
                    _payload(sequence),
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=True,
                    allow_nan=False,
                ).encode("utf-8")
                if bytes(row["payload_body"]) != expected:
                    raise AssertionError(f"Delivery {sequence} payload bytes do not match version 1.")
                if row["payload_format_version"] != 1:
                    raise AssertionError(f"Delivery {sequence} has unexpected payload format version.")

            connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": USER_ID})
    finally:
        engine.dispose()
    print(
        f"Verified {DELIVERY_COUNT} historical rows as version 1 across the 500-row batch boundary "
        "and one post-expansion legacy insert as version 2; test rows removed."
    )

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in {"seed", "seed-legacy", "verify"}:
        raise SystemExit("Usage: python scripts/verify_payload_backfill.py seed|seed-legacy|verify")
    if sys.argv[1] == "seed":
        seed()
    elif sys.argv[1] == "seed-legacy":
        seed_legacy_writer()
    else:
        verify()
