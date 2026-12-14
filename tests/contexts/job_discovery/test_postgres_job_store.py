"""The Postgres Job Store, run against the Job Store contract on a real test database."""

import asyncio
import os
from collections.abc import AsyncIterator, Callable
from datetime import timedelta

import pytest
from job_store_contract import SEEN_AT, JobStoreContract
from postgres_test_database import (
    TEST_DATABASE_URL_VARIABLE,
    apply_migrations,
    require_test_database,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel.ext.asyncio.session import AsyncSession

from jobler.contexts.job_discovery.job_store import JobStore
from jobler.contexts.job_discovery.listing import Listing
from jobler.contexts.job_discovery.postgres_job_store import PostgresJobStore
from jobler.infrastructure.database import create_database_engine, create_session_factory

pytestmark = pytest.mark.postgres

# Opposite lock orders deadlock only when the two transactions interleave, so try several times.
OPPOSITE_ORDER_ROUNDS = 10


@pytest.fixture(scope="session")
def test_database_url() -> str:
    """The migrated test database, or a skip when none is given."""
    url = os.environ.get(TEST_DATABASE_URL_VARIABLE)
    if not url:
        pytest.skip(f"{TEST_DATABASE_URL_VARIABLE} is not set")
    require_test_database(url)
    apply_migrations(url)
    return url


@pytest.fixture
async def session_factory(
    test_database_url: str,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Sessions on the test database, whose tables start empty for every test."""
    engine = create_database_engine(test_database_url)
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE listings, jobs RESTART IDENTITY CASCADE"))
    yield create_session_factory(engine)
    await engine.dispose()


class TestPostgresJobStoreMeetsTheContract(JobStoreContract):
    @pytest.fixture
    def job_store(self, session_factory: async_sessionmaker[AsyncSession]) -> JobStore:
        return PostgresJobStore(session_factory)


async def test_two_concurrent_saves_of_a_new_listing_make_one_job(
    session_factory: async_sessionmaker[AsyncSession], make_listing: Callable[..., Listing]
) -> None:
    job_store = PostgresJobStore(session_factory)
    listing = make_listing()

    first_save, second_save = await asyncio.gather(
        job_store.save_listings([listing], SEEN_AT),
        job_store.save_listings([listing], SEEN_AT),
    )

    [stored] = await job_store.list_jobs(SEEN_AT)
    assert [first_save[0].id, second_save[0].id] == [stored.id, stored.id]


async def test_two_saves_of_the_same_listings_in_opposite_orders_both_succeed(
    session_factory: async_sessionmaker[AsyncSession], make_listing: Callable[..., Listing]
) -> None:
    job_store = PostgresJobStore(session_factory)
    first, second = make_listing(source_job_id="a"), make_listing(source_job_id="b")

    for _ in range(OPPOSITE_ORDER_ROUNDS):
        await asyncio.gather(
            job_store.save_listings([first, second], SEEN_AT),
            job_store.save_listings([second, first], SEEN_AT),
        )

    assert len(await job_store.list_jobs(SEEN_AT)) == 2


async def test_stored_dates_come_back_in_utc_whatever_timezone_the_client_asks_for(
    test_database_url: str,
    make_listing: Callable[..., Listing],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # PGTZ sets the session's TimeZone, as a server or role default would.
    monkeypatch.setenv("PGTZ", "Europe/Paris")
    engine = create_database_engine(test_database_url)
    job_store = PostgresJobStore(create_session_factory(engine))
    await job_store.save_listings([make_listing(source_job_id="timezone")], SEEN_AT)

    stored_jobs = await job_store.list_jobs(SEEN_AT)
    await engine.dispose()

    [stored] = [each for each in stored_jobs if each.job.listings[0].source_job_id == "timezone"]
    assert stored.first_seen_at.utcoffset() == timedelta(0)
    assert stored.job.posted_at.utcoffset() == timedelta(0)
