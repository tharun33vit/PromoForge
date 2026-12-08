"""Alembic migration environment configuration."""

from contextlib import contextmanager
from logging.config import fileConfig
from typing import Iterator

from alembic import context
from sqlalchemy import engine_from_config, pool, text
from sqlalchemy.engine import Engine

import app.db.models  # noqa: F401
from app.core.config import settings
from app.db.session import Base

config = context.config
config.set_main_option("sqlalchemy.url", settings.database_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

ALEMBIC_LOCK_SQL = "SELECT pg_advisory_lock(hashtext('promoforge_alembic_schema'))"
ALEMBIC_UNLOCK_SQL = "SELECT pg_advisory_unlock(hashtext('promoforge_alembic_schema'))"


@contextmanager
def _postgresql_migration_lock(connectable: Engine) -> Iterator[None]:
    """Serialize concurrent Alembic migrations across replicas with a session lock."""
    if connectable.dialect.name != "postgresql":
        yield
        return

    lock_conn = connectable.connect().execution_options(isolation_level="AUTOCOMMIT")
    try:
        lock_conn.execute(text(ALEMBIC_LOCK_SQL))
        yield
    finally:
        try:
            lock_conn.execute(text(ALEMBIC_UNLOCK_SQL))
        finally:
            lock_conn.close()


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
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
    """Run migrations in 'online' mode under a PostgreSQL advisory lock."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with _postgresql_migration_lock(connectable):
        with connectable.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata)
            with context.begin_transaction():
                context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
