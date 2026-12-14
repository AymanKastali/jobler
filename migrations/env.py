"""Runs the migrations on an async engine, against the database Jobler's settings name.

A caller that sets sqlalchemy.url on the Alembic config (the Postgres tests) overrides the settings.
"""

import asyncio

from alembic import context
from sqlalchemy import Connection, pool
from sqlalchemy.ext.asyncio import create_async_engine

from jobler.contexts.candidate import postgres_profile_store
from jobler.contexts.job_discovery import postgres_job_store
from jobler.infrastructure import postgres_llm_cache
from jobler.infrastructure.database import TABLE_METADATA
from jobler.settings import Settings

# Importing a Postgres module adds its tables to TABLE_METADATA, which the migrations compare with.
TABLE_MODULES = (postgres_job_store, postgres_llm_cache, postgres_profile_store)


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
