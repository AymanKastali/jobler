"""The background runner on real Postgres stores and the Postgres checkpointer."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from datetime import datetime

import pytest
from postgres_test_database import session_factory_on_empty_tables
from search_fakes import (
    NOW,
    PROFILE,
    ConstantJudge,
    CountingSourceAdapter,
    create_running_search,
    search_services,
)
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


async def no_sweep() -> None:
    pass


class SweepingStoreRightAfterCreate(PostgresSearchStore):
    """Runs another runner's orphan sweep the moment a new Search is created, and records what
    the sweep left: the window in which a second start would sweep first."""

    def __init__(self, engine: AsyncEngine) -> None:
        super().__init__(engine)
        self.sweep_orphans: Callable[[], Awaitable[None]] = no_sweep
        self.status_after_sweep: SearchStatus | None = None

    @asynccontextmanager
    async def create_holding_run_lock(  # ty: ignore[invalid-method-override]
        self, filters: Filters, *, remote_excluded_by_profile: bool, started_at: datetime
    ) -> AsyncIterator[int]:
        async with super().create_holding_run_lock(
            filters, remote_excluded_by_profile=remote_excluded_by_profile, started_at=started_at
        ) as search_id:
            await self.sweep_orphans()
            swept = await self.get(search_id)
            assert swept is not None
            self.status_after_sweep = swept.status
            yield search_id


async def test_another_runners_orphan_sweep_leaves_a_search_being_started_running(
    engine: AsyncEngine, test_database_url: str
) -> None:
    search_store = SweepingStoreRightAfterCreate(engine)
    services = search_services(
        source_adapters=[CountingSourceAdapter()],
        judge=ConstantJudge(),
        job_store=PostgresJobStore(create_session_factory(engine)),
        search_store=search_store,
    )

    async with postgres_workflow_runner(search_workflow(services), test_database_url) as workflow:
        runner = BackgroundSearchRunner(
            workflow, services, await saved_profile_store(), SearchEventBroker()
        )
        other_runner = BackgroundSearchRunner(
            workflow,
            postgres_services(engine, CountingSourceAdapter(), ConstantJudge()),
            InMemoryProfileStore(),
            SearchEventBroker(),
        )
        search_store.sweep_orphans = other_runner.interrupt_orphans
        search_id = await runner.start(Filters())
        await wait_until_finished(search_store, search_id)

    assert search_store.status_after_sweep is SearchStatus.RUNNING


async def test_a_second_resume_while_the_lock_is_held_is_refused(
    engine: AsyncEngine, test_database_url: str
) -> None:
    judge = ConstantJudge(errors_before_answering=[LlmUnavailable("down") for _ in range(3)])
    services = postgres_services(engine, CountingSourceAdapter(), judge)
    other_engine = create_database_engine(test_database_url)
    other_process_store = PostgresSearchStore(other_engine)

    try:
        async with postgres_workflow_runner(
            search_workflow(services), test_database_url
        ) as workflow:
            runner = BackgroundSearchRunner(
                workflow, services, await saved_profile_store(), SearchEventBroker()
            )
            search_id = await runner.start(Filters())
            await wait_until_finished(services.search_store, search_id)
            async with other_process_store.hold_run_lock(search_id):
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
    search_id = await create_running_search(
        services.search_store, Filters(), remote_excluded_by_profile=False, started_at=NOW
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
