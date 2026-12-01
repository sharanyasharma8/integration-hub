"""One-off command to re-encrypt all webhook secrets with the active key."""
from app.core.database import SessionLocal
from app.models.webhook import Webhook
from app.utils.webhook_secrets import rotate_encrypted_secret


def main() -> None:
    db = SessionLocal()
    try:
        rows = db.query(Webhook).all()
        for webhook in rows:
            webhook.signing_secret = rotate_encrypted_secret(webhook.signing_secret)
        db.commit()
        print(f"Re-encrypted {len(rows)} webhook signing secret(s).")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
