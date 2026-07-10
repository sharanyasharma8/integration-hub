"""
Alembic environment configuration.

Deliberately overrides the sqlalchemy.url from alembic.ini with the
application's own `settings.DATABASE_URL`. This guarantees migrations
always run against whatever database the app itself is configured
for (via environment variables), rather than requiring a
separately-maintained, easily-drifting connection string inside
alembic.ini.

`target_metadata` is set to the shared `Base.metadata`, and
`app.models` is imported for its side effect of registering every
model class on that metadata — this is what makes
`alembic revision --autogenerate` actually detect your models.
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

import app.models  # noqa: F401  (side effect: registers all models on Base.metadata)
from app.core.config import settings
from app.core.database import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

config.set_main_option("sqlalchemy.url", settings.DATABASE_URL)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations without a live DB connection, emitting raw SQL."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against a live DB connection."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
