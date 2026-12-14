"""Runs the migrations on an async engine, against the database Jobler's settings name.

A caller that sets sqlalchemy.url on the Alembic config (the Postgres tests) overrides the settings.
"""

import asyncio

from alembic import context
from sqlalchemy import Connection, Index, Table, pool
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.sql.schema import SchemaItem

from jobler.contexts.candidate import postgres_profile_store
from jobler.contexts.job_discovery import postgres_job_store, postgres_search_store
from jobler.infrastructure import postgres_llm_cache
from jobler.infrastructure.database import TABLE_METADATA
from jobler.infrastructure.langgraph_runner import CHECKPOINT_TABLES
from jobler.settings import Settings

# Importing a Postgres module adds its tables to TABLE_METADATA, which the migrations compare with.
TABLE_MODULES = (
    postgres_job_store,
    postgres_llm_cache,
    postgres_profile_store,
    postgres_search_store,
)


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
    context.configure(
        connection=connection, target_metadata=TABLE_METADATA, include_object=include_object
    )
    with context.begin_transaction():
        context.run_migrations()


def include_object(
    schema_object: SchemaItem,
    name: str | None,  # noqa: ARG001 - Alembic's signature
    type_: str,  # noqa: ARG001
    reflected: bool,  # noqa: FBT001
    compare_to: SchemaItem | None,  # noqa: ARG001
) -> bool:
    """Leave the LangGraph checkpointer's tables and their indexes to the library that owns them."""
    if not reflected:
        return True
    return _table_name_of(schema_object) not in CHECKPOINT_TABLES


def _table_name_of(schema_object: SchemaItem) -> str | None:
    if isinstance(schema_object, Table):
        return schema_object.name
    is_index_on_a_table = isinstance(schema_object, Index) and schema_object.table is not None
    if is_index_on_a_table:
        return schema_object.table.name
    return None


run_migrations()
