"""The migrations run both ways, so a release can be rolled back."""

import asyncio
from collections.abc import Callable

import pytest
from alembic import command
from postgres_test_database import alembic_config
from pydantic import BaseModel
from sqlalchemy import create_engine, inspect, text

from jobler.contexts.job_discovery.job import Job
from jobler.contexts.job_discovery.listing import Listing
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


STORED_BEFORE_SEARCHES = {
    "title": "Backend Engineer",
    "company": "R&amp;D Labs",
    "location": "Remote: Turkey, The Netherlands, Atlantis",
    "description": "<p><strong>Python</strong> &amp; APIs.</p><ul><li>Remote</li></ul>",
}


def test_the_search_migration_fills_the_filter_columns_of_jobs_already_stored(
    test_database_url: str, make_listing: Callable[..., Listing]
) -> None:
    config = alembic_config(test_database_url)
    command.downgrade(config, "0003")
    engine = create_engine(test_database_url)
    try:
        with engine.begin() as connection:
            job_id = connection.execute(
                text(
                    "INSERT INTO jobs (first_seen_at, last_seen_at)"
                    " VALUES (now(), now()) RETURNING id"
                )
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO listings (job_id, source, source_job_id, title, company, location,"
                    " description, url, posted_at) VALUES (:job_id, 'himalayas', 'job-1', :title,"
                    " :company, :location, :description, 'https://example.com/1', now())"
                ),
                {"job_id": job_id, **STORED_BEFORE_SEARCHES},
            )
        command.upgrade(config, "head")
        with engine.connect() as connection:
            backfilled = connection.execute(
                text(
                    "SELECT countries, is_restricted_to_unknown_countries, keyword_text"
                    " FROM jobs WHERE id = :job_id"
                ),
                {"job_id": job_id},
            ).one()
    finally:
        engine.dispose()

    listing = make_listing(**STORED_BEFORE_SEARCHES)
    assert backfilled.countries == ["TR", "NL"]
    assert backfilled.is_restricted_to_unknown_countries is False
    assert backfilled.keyword_text == Job((listing,)).keyword_text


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
