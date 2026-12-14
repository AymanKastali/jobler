"""Fetching: every Source for every query, the open Listings stored, failed Sources reported."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest

from jobler.contexts.job_discovery.in_memory_job_store import InMemoryJobStore
from jobler.contexts.job_discovery.listing import Listing, Workplace
from jobler.contexts.job_discovery.source_adapter import SourceFetchError, SourceQuery, SourceTerms
from jobler.workflows.search import (
    UNSEEN_JOB_RETENTION,
    delete_expired_jobs,
    fetch_and_store_listings,
)

type MakeListing = Callable[..., Listing]

NOW = datetime(2026, 12, 14, 10, tzinfo=UTC)
PYTHON = SourceQuery(("python",))
GO = SourceQuery(("go",))


@dataclass
class RecordingAdapter:
    """A Source reporting scripted Listings per query, failing scripted queries, recording all."""

    source: str
    listings_by_query: dict[SourceQuery, tuple[Listing, ...]] = field(default_factory=dict)
    failing_queries: frozenset[SourceQuery] = frozenset()
    fetched_queries: list[SourceQuery] = field(default_factory=list)

    @property
    def terms(self) -> SourceTerms:
        return SourceTerms(source=self.source, max_requests_per_minute=60)

    @property
    def listed_workplaces(self) -> frozenset[Workplace]:
        return frozenset(Workplace)

    async def fetch_listings(self, query: SourceQuery) -> tuple[Listing, ...]:
        self.fetched_queries.append(query)
        if query in self.failing_queries:
            raise SourceFetchError(self.source)
        return self.listings_by_query.get(query, ())


def listings_of(source: str, job_ids: list[str], make_listing: MakeListing) -> tuple[Listing, ...]:
    return tuple(make_listing(source=source, source_job_id=job_id) for job_id in job_ids)


async def test_every_source_is_fetched_for_every_query() -> None:
    first, second = RecordingAdapter("first"), RecordingAdapter("second")

    await fetch_and_store_listings([PYTHON, GO], [first, second], InMemoryJobStore(), NOW)

    assert first.fetched_queries == [PYTHON, GO]
    assert second.fetched_queries == [PYTHON, GO]


async def test_listing_counts_are_per_source(make_listing: MakeListing) -> None:
    shared = make_listing(source="first", source_job_id="shared")
    first = RecordingAdapter(
        "first",
        {
            PYTHON: (shared, *listings_of("first", ["a"], make_listing)),
            GO: (shared,),
        },
    )
    second = RecordingAdapter("second", {GO: listings_of("second", ["b", "c", "d"], make_listing)})

    result = await fetch_and_store_listings([PYTHON, GO], [first, second], InMemoryJobStore(), NOW)

    assert result.listing_count_by_source == {"first": 2, "second": 3}
    assert len(result.stored_jobs) == 5
    assert result.failed_sources == ()


async def test_a_source_failing_one_query_is_failed_and_its_other_listings_are_kept(
    make_listing: MakeListing,
) -> None:
    job_store = InMemoryJobStore()
    flaky = RecordingAdapter(
        "flaky",
        {PYTHON: listings_of("flaky", ["a"], make_listing)},
        failing_queries=frozenset({GO}),
    )

    result = await fetch_and_store_listings([PYTHON, GO], [flaky], job_store, NOW)

    assert result.failed_sources == ("flaky",)
    assert result.listing_count_by_source == {}
    assert [stored.job.listings[0].source_job_id for stored in result.stored_jobs] == ["a"]
    assert len(await job_store.list_jobs(NOW)) == 1


async def test_a_failing_source_is_logged_with_its_cause(caplog: pytest.LogCaptureFixture) -> None:
    broken = RecordingAdapter("broken", failing_queries=frozenset({PYTHON}))

    await fetch_and_store_listings([PYTHON], [broken], InMemoryJobStore(), NOW)

    [record] = caplog.records
    assert record.levelname == "WARNING"
    assert "broken" in record.getMessage()
    assert record.exc_info is not None


async def test_expired_listings_are_not_stored(make_listing: MakeListing) -> None:
    job_store = InMemoryJobStore()
    expired = make_listing(source_job_id="expired", expires_at=NOW - timedelta(minutes=1))
    open_listing = make_listing(source_job_id="open", expires_at=NOW + timedelta(days=7))
    adapter = RecordingAdapter("himalayas", {PYTHON: (expired, open_listing)})

    result = await fetch_and_store_listings([PYTHON], [adapter], job_store, NOW)

    assert [stored.job.listings[0] for stored in result.stored_jobs] == [open_listing]
    assert [stored.job.listings[0] for stored in await job_store.list_jobs(NOW)] == [open_listing]


async def test_a_second_fetch_updates_last_seen_without_duplicating(
    make_listing: MakeListing,
) -> None:
    job_store = InMemoryJobStore()
    adapter = RecordingAdapter("himalayas", {PYTHON: listings_of("himalayas", ["a"], make_listing)})
    later = NOW + timedelta(days=1)

    await fetch_and_store_listings([PYTHON], [adapter], job_store, NOW)
    await fetch_and_store_listings([PYTHON], [adapter], job_store, later)

    [stored] = await job_store.list_jobs(later)
    assert (stored.first_seen_at, stored.last_seen_at) == (NOW, later)


async def test_delete_expired_jobs_uses_the_retention(make_listing: MakeListing) -> None:
    job_store = InMemoryJobStore()
    long_ago = NOW - UNSEEN_JOB_RETENTION - timedelta(days=1)
    await job_store.save_listings([make_listing(source_job_id="long-unseen")], long_ago)
    await job_store.save_listings(
        [
            make_listing(source_job_id="expired", expires_at=NOW - timedelta(hours=1)),
            make_listing(source_job_id="fresh"),
        ],
        NOW - timedelta(days=1),
    )

    await delete_expired_jobs(job_store, NOW)

    remaining = await job_store.list_jobs(NOW - timedelta(days=2))
    assert [stored.job.listings[0].source_job_id for stored in remaining] == ["fresh"]
