"""Alembic environment (async, ADR-002).

Migrations run as ``aifp_owner`` via ``AIFP_DATABASE_MIGRATION_URL`` (12 §5.1, §9). Tests may
pass a URL through ``config.attributes["database_url"]`` instead.
"""

from __future__ import annotations

import asyncio

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from aifp.core.logging import configure_logging
from aifp.core.settings import Settings

config = context.config
settings = Settings()

# ORM metadata arrives with the first tables in P1 (E1.2); until then migrations are explicit.
target_metadata = None


def _database_url() -> str:
    override = config.attributes.get("database_url")
    if isinstance(override, str):
        return override
    if settings.database_migration_url is None:
        msg = "AIFP_DATABASE_MIGRATION_URL (or AIFP_DATABASE_MIGRATION_URL_FILE) is required"
        raise RuntimeError(msg)
    return settings.database_migration_url.get_secret_value()


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_sync(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_async_engine(_database_url(), poolclass=pool.NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run_sync)
    finally:
        await engine.dispose()


if not config.attributes.get("skip_logging_setup"):
    configure_logging(settings.log_level, settings.log_format)

if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
