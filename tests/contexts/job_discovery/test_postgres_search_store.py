"""The Postgres Search Store, run against the Search Store contract on a real test database."""

from collections.abc import AsyncIterator, Callable

import pytest
from postgres_test_database import session_factory_on_empty_tables
from ranking_fakes import match_scoring
from search_fakes import create_running_search
from search_store_contract import STARTED_AT, SearchStoreContract, job_ids
from sqlalchemy import Connection, event, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from sqlmodel.ext.asyncio.session import AsyncSession

from jobler.contexts.job_discovery.filters import Filters
from jobler.contexts.job_discovery.job_store import JobStore
from jobler.contexts.job_discovery.listing import Listing
from jobler.contexts.job_discovery.postgres_job_store import PostgresJobStore
from jobler.contexts.job_discovery.postgres_search_store import PostgresSearchStore
from jobler.contexts.job_discovery.search_store import SearchLocked, SearchStore
from jobler.infrastructure.database import create_database_engine

pytestmark = pytest.mark.postgres

SEARCH_TABLES = "search_matches, searches, listings, jobs"


@pytest.fixture
async def session_factory(
    test_database_url: str,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    async with session_factory_on_empty_tables(test_database_url, SEARCH_TABLES) as factory:
        yield factory


@pytest.fixture
def engine(session_factory: async_sessionmaker[AsyncSession]) -> AsyncEngine:
    bound_engine = session_factory.kw["bind"]
    assert isinstance(bound_engine, AsyncEngine)
    return bound_engine


class TestPostgresSearchStoreMeetsTheContract(SearchStoreContract):
    @pytest.fixture
    def search_store(self, engine: AsyncEngine) -> SearchStore:
        return PostgresSearchStore(engine)

    @pytest.fixture
    def job_store(self, session_factory: async_sessionmaker[AsyncSession]) -> JobStore:
        return PostgresJobStore(session_factory)


async def test_the_run_lock_is_held_across_two_stores_on_one_database(
    engine: AsyncEngine, test_database_url: str
) -> None:
    other_engine = create_database_engine(test_database_url)
    first_store, second_store = PostgresSearchStore(engine), PostgresSearchStore(other_engine)
    search_id = await create_running_search(
        first_store, Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
    )

    try:
        async with first_store.hold_run_lock(search_id):
            with pytest.raises(SearchLocked):
                async with second_store.hold_run_lock(search_id):
                    pass
        async with second_store.hold_run_lock(search_id):
            pass
    finally:
        await other_engine.dispose()


class CommitFailure(Exception):
    """The commit that would have made a run lock's transaction final never arrived."""


def fail_the_next_commit(engine: AsyncEngine) -> None:
    """Fail the engine's next commit, as when it is cancelled after Postgres granted a lock."""

    def fail_once(_connection: Connection) -> None:
        event.remove(engine.sync_engine, "commit", fail_once)
        raise CommitFailure

    event.listen(engine.sync_engine, "commit", fail_once)


async def test_a_run_lock_whose_commit_fails_is_freed(
    engine: AsyncEngine, test_database_url: str
) -> None:
    search_store = PostgresSearchStore(engine)
    search_id = await create_running_search(
        search_store, Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
    )
    other_engine = create_database_engine(test_database_url)
    fail_the_next_commit(engine)

    try:
        with pytest.raises(CommitFailure):
            async with search_store.hold_run_lock(search_id):
                pass
        async with PostgresSearchStore(other_engine).hold_run_lock(search_id):
            pass
    finally:
        await other_engine.dispose()


async def test_a_search_whose_creating_commit_fails_leaves_no_run_lock_held(
    engine: AsyncEngine, test_database_url: str
) -> None:
    search_store = PostgresSearchStore(engine)
    other_engine = create_database_engine(test_database_url)
    fail_the_next_commit(engine)

    try:
        with pytest.raises(CommitFailure):
            async with search_store.create_holding_run_lock(
                Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
            ):
                pass
        async with search_store.create_holding_run_lock(
            Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
        ) as search_id:
            pass
        # The failed insert rolled back but used up the ID before this one, and took its lock.
        failed_search_id = search_id - 1
        async with PostgresSearchStore(other_engine).hold_run_lock(failed_search_id):
            pass
    finally:
        await other_engine.dispose()


async def test_deleting_a_job_deletes_its_search_matches(
    engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    make_listing: Callable[..., Listing],
) -> None:
    search_store = PostgresSearchStore(engine)
    [job_id] = await job_ids(PostgresJobStore(session_factory), make_listing, 1)
    search_id = await create_running_search(
        search_store, Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
    )
    await search_store.save_match(search_id, job_id, match_scoring(70), 1)

    async with engine.begin() as connection:
        await connection.execute(text("DELETE FROM jobs WHERE id = :id"), {"id": job_id})

    assert await search_store.matches(search_id) == ()
