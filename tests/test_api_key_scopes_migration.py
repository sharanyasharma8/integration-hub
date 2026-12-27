"""PostgreSQL migration coverage for least-privilege API-key scopes."""

from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.core.config import settings


def test_api_key_scope_migration_backfills_existing_keys_and_defaults_new_keys():
    repository_root = Path(__file__).resolve().parents[1]
    schema_name = f"api_key_scopes_migration_{uuid.uuid4().hex}"
    existing_key_id = uuid.uuid4()
    new_key_id = uuid.uuid4()
    engine = create_engine(settings.DATABASE_URL, poolclass=NullPool)

    try:
        with engine.connect() as connection:
            connection.exec_driver_sql(f'CREATE SCHEMA "{schema_name}"')
            connection.exec_driver_sql(f'SET search_path TO "{schema_name}"')
            connection.exec_driver_sql(
                "CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY NOT NULL)"
            )
            connection.exec_driver_sql(
                "INSERT INTO alembic_version (version_num) VALUES ('0008_catalog_ingest_lease')"
            )
            connection.exec_driver_sql(
                "CREATE TABLE api_keys (id UUID PRIMARY KEY NOT NULL)"
            )
            connection.execute(
                text("INSERT INTO api_keys (id) VALUES (:key_id)"),
                {"key_id": existing_key_id},
            )
            connection.commit()

            config = Config(str(repository_root / "alembic.ini"))
            config.set_main_option("script_location", str(repository_root / "alembic"))
            config.attributes["connection"] = connection
            command.upgrade(config, "head")

            existing_scopes = connection.execute(
                text("SELECT scopes FROM api_keys WHERE id = :key_id"),
                {"key_id": existing_key_id},
            ).scalar_one()
            assert existing_scopes == ["events:trigger"]

            connection.execute(
                text("INSERT INTO api_keys (id) VALUES (:key_id)"),
                {"key_id": new_key_id},
            )
            connection.commit()
            new_scopes = connection.execute(
                text("SELECT scopes FROM api_keys WHERE id = :key_id"),
                {"key_id": new_key_id},
            ).scalar_one()
            assert new_scopes == ["events:trigger"]

            current_revision = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            assert current_revision == "0009_api_key_scopes"
    finally:
        with engine.connect() as cleanup:
            cleanup.rollback()
            cleanup.exec_driver_sql("SET search_path TO public")
            cleanup.commit()
            cleanup.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')
            cleanup.commit()
        engine.dispose()
