"""Revision-chain and PostgreSQL data-backfill checks for catalog migrations."""

from datetime import timedelta
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.core.config import settings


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
    telemetry = revisions.get_revision("0009_device_telemetry")
    assert telemetry is not None
    assert telemetry.down_revision == "0008_catalog_ingest_lease"
    assert revisions.get_current_head() == "0009_device_telemetry"


def test_lease_migration_backfills_existing_processing_runs_with_grace_lease():
    """0008 makes pre-existing processing rows satisfy the lease constraint."""
    repository_root = Path(__file__).resolve().parents[2]
    schema_name = f"catalog_lease_migration_{uuid.uuid4().hex}"
    processing_run_id = uuid.uuid4()
    terminal_run_id = uuid.uuid4()
    engine = create_engine(settings.DATABASE_URL, poolclass=NullPool)

    try:
        with engine.connect() as connection:
            # Seed only the 0007-era schema/version. Stop at 0008 so this test
            # isolates the lease migration from later domain migrations.
            connection.exec_driver_sql(f'CREATE SCHEMA "{schema_name}"')
            connection.exec_driver_sql(f'SET search_path TO "{schema_name}"')
            connection.exec_driver_sql(
                "CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY NOT NULL)"
            )
            connection.exec_driver_sql(
                "INSERT INTO alembic_version (version_num) VALUES ('0007_catalog_integrity')"
            )
            connection.exec_driver_sql(
                """
                CREATE TABLE catalog_ingestion_runs (
                    id UUID PRIMARY KEY,
                    status VARCHAR(32) NOT NULL
                )
                """
            )
            connection.execute(
                text(
                    "INSERT INTO catalog_ingestion_runs (id, status) "
                    "VALUES (:processing_id, 'processing'), (:terminal_id, 'completed')"
                ),
                {
                    "processing_id": processing_run_id,
                    "terminal_id": terminal_run_id,
                },
            )
            connection.commit()

            config = Config(str(repository_root / "alembic.ini"))
            config.set_main_option("script_location", str(repository_root / "alembic"))
            config.attributes["connection"] = connection
            command.upgrade(config, "0008_catalog_ingest_lease")

            rows = connection.execute(
                text(
                    "SELECT id, status, lease_token, lease_expires_at "
                    "FROM catalog_ingestion_runs"
                )
            ).mappings().all()
            by_id = {row["id"]: row for row in rows}
            assert set(by_id) == {processing_run_id, terminal_run_id}

            database_now = connection.execute(text("SELECT now()")).scalar_one()
            processing = by_id[processing_run_id]
            assert processing["lease_token"] is not None
            assert processing["lease_expires_at"] >= database_now + timedelta(minutes=4)
            assert processing["lease_expires_at"] <= database_now + timedelta(minutes=6)

            terminal = by_id[terminal_run_id]
            assert terminal["lease_token"] is None
            assert terminal["lease_expires_at"] is None

            current_revision = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            assert current_revision == "0008_catalog_ingest_lease"
    finally:
        with engine.connect() as cleanup:
            cleanup.rollback()
            cleanup.exec_driver_sql("SET search_path TO public")
            cleanup.commit()
            cleanup.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')
            cleanup.commit()
        engine.dispose()
