"""Revision-chain checks for the catalog integrity migration."""
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory


def test_catalog_integrity_revision_follows_catalog_domain_revision():
    repository_root = Path(__file__).resolve().parents[2]
    config = Config(str(repository_root / "alembic.ini"))
    config.set_main_option("script_location", str(repository_root / "alembic"))
    revisions = ScriptDirectory.from_config(config)

    integrity = revisions.get_revision("0007_catalog_integrity")
    assert integrity is not None
    assert integrity.down_revision == "0006_catalog_domain"
    lease = revisions.get_revision("0008_catalog_ingest_lease")
    assert lease is not None
    assert lease.down_revision == "0007_catalog_integrity"
    assert revisions.get_current_head() == "0008_catalog_ingest_lease"
