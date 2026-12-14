"""The Postgres Job Store, run against the Job Store contract on a real test database."""

import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import timedelta
from decimal import Decimal

import pytest
from job_store_contract import MODEL, NOW, SEEN_AT, JobStoreContract, axis
from pgvector.sqlalchemy import Vector
from postgres_test_database import session_factory_on_empty_tables
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel.ext.asyncio.session import AsyncSession

from jobler.contexts.job_discovery.filters import CountryScope, MinimumSalary, RetrievalFilters
from jobler.contexts.job_discovery.job_store import (
    EMBEDDING_DIMENSIONS,
    RETRIEVAL_ARM_SIZE,
    JobStore,
    RetrievalQuery,
)
from jobler.contexts.job_discovery.listing import Listing, Workplace
from jobler.contexts.job_discovery.postgres_job_store import (
    _HYBRID_RETRIEVAL,
    PostgresJobStore,
    _filter_parameters,
)
from jobler.infrastructure.database import create_database_engine, create_session_factory

pytestmark = pytest.mark.postgres

# Opposite lock orders deadlock only when the two transactions interleave, so try several times.
OPPOSITE_ORDER_ROUNDS = 10


@pytest.fixture
async def session_factory(
    test_database_url: str,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Sessions on the test database, whose tables start empty for every test."""
    async with session_factory_on_empty_tables(test_database_url, "listings, jobs") as factory:
        yield factory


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


EVERY_FILTER = RetrievalFilters(
    country_scope=CountryScope(
        countries=frozenset({"DE"}), remote_allowed=True, remote_countries=frozenset({"DE"})
    ),
    workplaces=frozenset({Workplace.REMOTE}),
    posted_after=SEEN_AT,
    sources=frozenset({"himalayas"}),
    companies=frozenset({"acme"}),
    min_salary=MinimumSalary(amount=Decimal(1), currency="EUR"),
    include_keywords=("C++",),
    exclude_keywords=("PHP",),
)


@pytest.mark.parametrize(
    "filters", [RetrievalFilters(), EVERY_FILTER], ids=["unfiltered", "filtered"]
)
async def test_the_vector_ranking_reads_the_hnsw_index(
    session_factory: async_sessionmaker[AsyncSession], filters: RetrievalFilters
) -> None:
    # On empty tables a full scan, or a sort of the few admitted Jobs, is cheapest, so both are
    # switched off: the plan then shows whether the query can use the index at all.
    explain_retrieval = text(f"EXPLAIN {_HYBRID_RETRIEVAL.text}").bindparams(
        bindparam("embedding", type_=Vector(EMBEDDING_DIMENSIONS))
    )
    parameters = {
        "now": SEEN_AT,
        "keyword_query": '"Python"',
        "embedding": [1.0] * EMBEDDING_DIMENSIONS,
        "arm_size": 200,
        "rrf_k": 60,
        "limit": 200,
        **_filter_parameters(filters),
    }
    async with session_factory() as session, session.begin():
        connection = await session.connection()
        await connection.execute(text("SET LOCAL enable_seqscan = off"))
        await connection.execute(text("SET LOCAL enable_sort = off"))
        plan_rows = await connection.execute(explain_retrieval, parameters)
        plan = "\n".join(row[0] for row in plan_rows)

    assert "ix_jobs_embedding" in plan


async def test_narrow_filters_still_fill_the_vector_ranking(
    session_factory: async_sessionmaker[AsyncSession], make_listing: Callable[..., Listing]
) -> None:
    # Every rejected Job lies nearer the query than the one admitted Job, filling the first pass
    # of the HNSW scan; only a scan that keeps going finds the admitted one.
    job_store = PostgresJobStore(session_factory)
    rejected_listings = [
        make_listing(source_job_id=f"near-{number}", company="Near")
        for number in range(RETRIEVAL_ARM_SIZE)
    ]
    rejected_jobs = await job_store.save_listings(rejected_listings, SEEN_AT)
    for stored in rejected_jobs:
        await job_store.save_embedding(stored, MODEL, axis(0))
    [admitted] = await job_store.save_listings(
        [make_listing(source_job_id="far", company="Far")], SEEN_AT
    )
    await job_store.save_embedding(admitted, MODEL, axis(1))
    query = RetrievalQuery(
        ("no-keyword-matches-this",),
        axis(0),
        filters=RetrievalFilters(companies=frozenset({"far"})),
    )

    retrieved = await job_store.retrieve(query, NOW, 10)

    assert [stored.id for stored in retrieved] == [admitted.id]
