"""Verify or re-encrypt webhook secrets with the configured write format.

Run without --apply first. The default mode is read-only and verifies that
every stored secret can be decrypted by the configured dual-read keyrings.
"""
import argparse
from collections import Counter

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.webhook import Webhook
from app.utils.webhook_secrets import decrypt_signing_secret, rotate_encrypted_secret


def _format_name(value: str) -> str:
    if value.startswith("ihub-fernet:v1:"):
        return "fernet"
    if value.startswith("ihub-aes256gcm:v1:"):
        return "aes256gcm"
    return "legacy-plaintext"


def run(*, apply: bool, batch_size: int) -> Counter:
    db = SessionLocal()
    counts: Counter = Counter()
    last_id = None
    try:
        while True:
            query = db.query(Webhook).order_by(Webhook.id).limit(batch_size)
            if last_id is not None:
                query = query.filter(Webhook.id > last_id)
            rows = query.all()
            if not rows:
                break

            for webhook in rows:
                original = webhook.signing_secret
                plaintext = decrypt_signing_secret(
                    original, webhook_id=str(webhook.id)
                )
                counts[f"read_{_format_name(original)}"] += 1

                if apply:
                    converted = rotate_encrypted_secret(
                        original, webhook_id=str(webhook.id)
                    )
                    if decrypt_signing_secret(
                        converted, webhook_id=str(webhook.id)
                    ) != plaintext:
                        raise RuntimeError(
                            f"Webhook secret verification failed for webhook {webhook.id}."
                        )
                    webhook.signing_secret = converted
                    counts[f"written_{_format_name(converted)}"] += 1

            if apply:
                db.commit()
            last_id = rows[-1].id

        return counts
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write verified ciphertexts; without this flag the command is read-only",
    )
    parser.add_argument("--batch-size", type=int, default=500)
    args = parser.parse_args()
    if not 1 <= args.batch_size <= 5000:
        parser.error("--batch-size must be between 1 and 5000")

    counts = run(apply=args.apply, batch_size=args.batch_size)
    print(
        f"{'APPLIED' if args.apply else 'DRY RUN'}: "
        f"target write format is {settings.WEBHOOK_SECRET_ENCRYPTION_FORMAT}."
    )
    for name in ("fernet", "aes256gcm", "legacy-plaintext"):
        print(f"  read_{name}: {counts[f'read_{name}']}")
    if args.apply:
        for name in ("fernet", "aes256gcm"):
            print(f"  written_{name}: {counts[f'written_{name}']}")
    print("All processed secrets were authenticated and verified.")


if __name__ == "__main__":
    main()
