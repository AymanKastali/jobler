"""The background runner on real Postgres stores and the Postgres checkpointer."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress

import pytest
from postgres_test_database import session_factory_on_empty_tables
from search_fakes import NOW, PROFILE, ConstantJudge, CountingSourceAdapter, search_services
from sqlalchemy.ext.asyncio import AsyncEngine

from jobler.contexts.candidate.profile_store import InMemoryProfileStore
from jobler.contexts.job_discovery.filters import Filters
from jobler.contexts.job_discovery.postgres_job_store import PostgresJobStore
from jobler.contexts.job_discovery.postgres_search_store import PostgresSearchStore
from jobler.contexts.job_discovery.search_store import (
    InterruptionReason,
    SearchLocked,
    SearchStatus,
    SearchStore,
    StoredSearch,
)
from jobler.contexts.matching.judge import Judge
from jobler.infrastructure.database import create_database_engine, create_session_factory
from jobler.infrastructure.langgraph_runner import CHECKPOINT_TABLES, postgres_workflow_runner
from jobler.infrastructure.structured_llm import LlmUnavailable
from jobler.workflows.search_events import SearchEventBroker
from jobler.workflows.search_graph import SearchServices, search_workflow
from jobler.workflows.search_runner import BackgroundSearchRunner

pytestmark = pytest.mark.postgres

WAIT_SECONDS = 10
EMPTIED_TABLES = ", ".join(["search_matches", "searches", "listings", "jobs", *CHECKPOINT_TABLES])


@pytest.fixture
async def engine(test_database_url: str) -> AsyncIterator[AsyncEngine]:
    """An engine on the test database, with its Search, Job and checkpoint tables emptied."""
    # The checkpointer creates its tables on setup, so they exist before they are emptied.
    async with postgres_workflow_runner(search_workflow(search_services()), test_database_url):
        pass
    async with session_factory_on_empty_tables(test_database_url, EMPTIED_TABLES) as factory:
        bound_engine = factory.kw["bind"]
        assert isinstance(bound_engine, AsyncEngine)
        yield bound_engine


def postgres_services(
    engine: AsyncEngine, adapter: CountingSourceAdapter, judge: Judge
) -> SearchServices:
    return search_services(
        source_adapters=[adapter],
        judge=judge,
        job_store=PostgresJobStore(create_session_factory(engine)),
        search_store=PostgresSearchStore(engine),
    )


async def saved_profile_store() -> InMemoryProfileStore:
    profile_store = InMemoryProfileStore()
    await profile_store.save(PROFILE)
    return profile_store


async def wait_until_finished(search_store: SearchStore, search_id: int) -> StoredSearch:
    async with asyncio.timeout(WAIT_SECONDS):
        while True:
            search = await search_store.get(search_id)
            assert search is not None
            if search.status is not SearchStatus.RUNNING:
                with suppress(SearchLocked):
                    async with search_store.hold_run_lock(search_id):
                        return search
            await asyncio.sleep(0.05)


async def interrupted_search(search_store: SearchStore) -> int:
    search_id = await search_store.create(
        Filters(), remote_excluded_by_profile=False, started_at=NOW
    )
    await search_store.mark_interrupted(search_id, InterruptionReason.RESTARTED)
    return search_id


async def test_a_second_resume_while_the_lock_is_held_is_refused(
    engine: AsyncEngine, test_database_url: str
) -> None:
    services = postgres_services(engine, CountingSourceAdapter(), ConstantJudge())
    search_id = await interrupted_search(services.search_store)
    other_engine = create_database_engine(test_database_url)
    other_process_store = PostgresSearchStore(other_engine)

    try:
        async with (
            postgres_workflow_runner(search_workflow(services), test_database_url) as workflow,
            other_process_store.hold_run_lock(search_id),
        ):
            runner = BackgroundSearchRunner(
                workflow, services, await saved_profile_store(), SearchEventBroker()
            )
            with pytest.raises(SearchLocked):
                await runner.resume(search_id)
    finally:
        await other_engine.dispose()


async def test_an_interrupted_search_resumes_from_the_postgres_checkpoint_without_fetching_again(
    engine: AsyncEngine, test_database_url: str
) -> None:
    adapter = CountingSourceAdapter()
    judge = ConstantJudge(errors_before_answering=[LlmUnavailable("down") for _ in range(3)])
    services = postgres_services(engine, adapter, judge)
    profile_store = await saved_profile_store()
    async with postgres_workflow_runner(search_workflow(services), test_database_url) as workflow:
        first_process = BackgroundSearchRunner(
            workflow, services, profile_store, SearchEventBroker()
        )
        search_id = await first_process.start(Filters())
        interrupted = await wait_until_finished(services.search_store, search_id)

    async with postgres_workflow_runner(search_workflow(services), test_database_url) as workflow:
        second_process = BackgroundSearchRunner(
            workflow, services, profile_store, SearchEventBroker()
        )
        await second_process.resume(search_id)
        completed = await wait_until_finished(services.search_store, search_id)

    assert interrupted.interruption_reason is InterruptionReason.MODEL_UNREACHABLE
    assert completed.status is SearchStatus.COMPLETED
    assert set(adapter.fetch_counts.values()) == {1}
    assert len(await services.search_store.matches(search_id)) > 0


async def test_startup_leaves_a_search_alone_whose_lock_another_process_holds(
    engine: AsyncEngine, test_database_url: str
) -> None:
    services = postgres_services(engine, CountingSourceAdapter(), ConstantJudge())
    search_id = await services.search_store.create(
        Filters(), remote_excluded_by_profile=False, started_at=NOW
    )
    other_engine = create_database_engine(test_database_url)

    try:
        async with (
            postgres_workflow_runner(search_workflow(services), test_database_url) as workflow,
            PostgresSearchStore(other_engine).hold_run_lock(search_id),
        ):
            runner = BackgroundSearchRunner(
                workflow, services, await saved_profile_store(), SearchEventBroker()
            )
            await runner.interrupt_orphans()
    finally:
        await other_engine.dispose()

    search = await services.search_store.get(search_id)
    assert search is not None
    assert search.status is SearchStatus.RUNNING
