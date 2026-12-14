"""Runs the migrations on an async engine, against the database Jobler's settings name.

A caller that sets sqlalchemy.url on the Alembic config (the Postgres tests) overrides the settings.
"""

import asyncio

from alembic import context
from sqlalchemy import Connection, pool
from sqlalchemy.ext.asyncio import create_async_engine

from jobler.contexts.job_discovery.postgres_job_store import TABLE_METADATA
from jobler.settings import Settings


def run_migrations() -> None:
    database_url = context.config.get_main_option("sqlalchemy.url") or Settings().database_url
    asyncio.run(_run_migrations_on(database_url))


async def _run_migrations_on(database_url: str) -> None:
    # Not the app's create_database_engine: one connection for one run, so nothing is pooled.
    engine = create_async_engine(database_url, poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(_run_migrations_in)
    await engine.dispose()


def _run_migrations_in(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=TABLE_METADATA)
    with context.begin_transaction():
        context.run_migrations()


run_migrations()
