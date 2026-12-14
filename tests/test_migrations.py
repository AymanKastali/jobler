"""The migrations run both ways, so a release can be rolled back."""

import asyncio

import pytest
from alembic import command
from postgres_test_database import alembic_config
from pydantic import BaseModel
from sqlalchemy import create_engine, inspect

from jobler.infrastructure.langgraph_runner import CHECKPOINT_TABLES, postgres_workflow_runner
from jobler.infrastructure.workflow_runner import (
    WORKFLOW_FINISHED,
    EmitEvent,
    WorkflowDefinition,
    WorkflowStep,
)

pytestmark = pytest.mark.postgres


def table_exists(database_url: str, table_name: str) -> bool:
    engine = create_engine(database_url)
    try:
        return inspect(engine).has_table(table_name)
    finally:
        engine.dispose()


def test_the_latest_migration_downgrades_and_upgrades_cleanly(test_database_url: str) -> None:
    config = alembic_config(test_database_url)

    command.downgrade(config, "0001")
    assert not table_exists(test_database_url, "profiles")
    command.upgrade(config, "head")
    assert table_exists(test_database_url, "profiles")
    assert table_exists(test_database_url, "llm_cache")


def column_names(database_url: str, table_name: str) -> set[str]:
    engine = create_engine(database_url)
    try:
        return {column["name"] for column in inspect(engine).get_columns(table_name)}
    finally:
        engine.dispose()


def test_the_retrieval_columns_come_and_go_with_their_migration(test_database_url: str) -> None:
    config = alembic_config(test_database_url)

    command.downgrade(config, "0002")
    assert "embedding" not in column_names(test_database_url, "jobs")
    assert "search_vector" not in column_names(test_database_url, "listings")
    command.upgrade(config, "head")
    assert "embedding" in column_names(test_database_url, "jobs")
    assert "search_vector" in column_names(test_database_url, "listings")


def test_the_search_migration_comes_and_goes(test_database_url: str) -> None:
    config = alembic_config(test_database_url)

    command.downgrade(config, "0003")
    assert "countries" not in column_names(test_database_url, "jobs")
    assert not table_exists(test_database_url, "searches")
    assert not table_exists(test_database_url, "search_matches")
    command.upgrade(config, "head")
    assert "countries" in column_names(test_database_url, "jobs")
    assert table_exists(test_database_url, "searches")
    assert table_exists(test_database_url, "search_matches")


class _EmptyState(BaseModel):
    pass


async def _do_nothing(state: _EmptyState, emit: EmitEvent) -> _EmptyState:  # noqa: ARG001 - a step's signature
    return state


async def test_alembic_check_is_clean_with_the_checkpoint_tables_present(
    test_database_url: str,
) -> None:
    one_step = WorkflowDefinition(
        state_type=_EmptyState,
        steps=(WorkflowStep(name="only", action=_do_nothing, next_step=WORKFLOW_FINISHED),),
    )
    async with postgres_workflow_runner(one_step, test_database_url):
        pass

    assert all(table_exists(test_database_url, table) for table in CHECKPOINT_TABLES)
    await asyncio.to_thread(command.check, alembic_config(test_database_url))
