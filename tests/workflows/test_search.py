"""The Search: fetch from every Source, keep what the store holds fresh, report failed Sources."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest

from jobler.contexts.job_discovery.in_memory_job_store import InMemoryJobStore
from jobler.contexts.job_discovery.listing import Listing
from jobler.contexts.job_discovery.source_adapter import SourceFetchError, SourceTerms
from jobler.workflows.clock import Clock
from jobler.workflows.search import UNSEEN_JOB_RETENTION, run_search

type MakeListing = Callable[..., Listing]

NOW = datetime(2026, 12, 14, 10, tzinfo=UTC)
KEYWORDS = "python"


@dataclass(frozen=True)
class FakeAdapter:
    """A Source that reports the same Listings for any keywords."""

    source: str
    listings: tuple[Listing, ...]

    @property
    def terms(self) -> SourceTerms:
        return SourceTerms(source=self.source, max_requests_per_minute=60)

    async def fetch_listings(self, keywords: str) -> tuple[Listing, ...]:  # noqa: ARG002
        return self.listings


@dataclass(frozen=True)
class FailingAdapter:
    """A Source that cannot be reached."""

    source: str

    @property
    def terms(self) -> SourceTerms:
        return SourceTerms(source=self.source, max_requests_per_minute=60)

    async def fetch_listings(self, keywords: str) -> tuple[Listing, ...]:  # noqa: ARG002
        raise SourceFetchError(self.source)


def clock_at(moment: datetime) -> Clock:
    return lambda: moment


def listings_of(source: str, job_ids: list[str], make_listing: MakeListing) -> tuple[Listing, ...]:
    return tuple(make_listing(source=source, source_job_id=job_id) for job_id in job_ids)


async def test_jobs_come_back_in_each_sources_order_sources_in_the_order_given(
    make_listing: MakeListing,
) -> None:
    first = FakeAdapter("first", listings_of("first", ["b", "a"], make_listing))
    second = FakeAdapter("second", listings_of("second", ["d", "c"], make_listing))

    result = await run_search(
        KEYWORDS, [first, second], InMemoryJobStore(), clock_at(NOW), UNSEEN_JOB_RETENTION
    )

    returned = [stored.job.listings[0] for stored in result.jobs]
    assert returned == [*first.listings, *second.listings]
    assert result.failed_sources == ()


async def test_a_failing_source_is_reported_and_the_others_jobs_still_come_back(
    make_listing: MakeListing,
) -> None:
    working = FakeAdapter("working", listings_of("working", ["a"], make_listing))

    result = await run_search(
        KEYWORDS,
        [FailingAdapter("broken"), working],
        InMemoryJobStore(),
        clock_at(NOW),
        UNSEEN_JOB_RETENTION,
    )

    assert [stored.job.listings[0] for stored in result.jobs] == list(working.listings)
    assert result.failed_sources == ("broken",)


async def test_when_every_source_fails_there_are_no_jobs_and_all_are_reported() -> None:
    result = await run_search(
        KEYWORDS,
        [FailingAdapter("one"), FailingAdapter("two")],
        InMemoryJobStore(),
        clock_at(NOW),
        UNSEEN_JOB_RETENTION,
    )

    assert result.jobs == ()
    assert result.failed_sources == ("one", "two")


async def test_a_second_search_updates_last_seen_without_duplicating(
    make_listing: MakeListing,
) -> None:
    job_store = InMemoryJobStore()
    adapter = FakeAdapter("himalayas", listings_of("himalayas", ["a"], make_listing))
    later = NOW + timedelta(days=1)

    await run_search(KEYWORDS, [adapter], job_store, clock_at(NOW), UNSEEN_JOB_RETENTION)
    await run_search(KEYWORDS, [adapter], job_store, clock_at(later), UNSEEN_JOB_RETENTION)

    [stored] = await job_store.list_jobs(later)
    assert (stored.first_seen_at, stored.last_seen_at) == (NOW, later)


async def test_expired_and_long_unseen_jobs_are_deleted_before_the_fetch(
    make_listing: MakeListing,
) -> None:
    job_store = InMemoryJobStore()
    long_ago = NOW - UNSEEN_JOB_RETENTION - timedelta(days=1)
    expired = make_listing(source_job_id="expired", expires_at=NOW - timedelta(hours=1))
    long_unseen = make_listing(source_job_id="long-unseen")
    still_fresh = make_listing(source_job_id="still-fresh")
    await job_store.save_listings([long_unseen], long_ago)
    await job_store.save_listings([expired, still_fresh], NOW - timedelta(days=1))
    refetches_long_unseen = FakeAdapter("himalayas", (long_unseen,))

    await run_search(
        KEYWORDS, [refetches_long_unseen], job_store, clock_at(NOW), UNSEEN_JOB_RETENTION
    )

    before_the_expiry = NOW - timedelta(days=2)
    remaining = {
        stored.job.listings[0].source_job_id: stored
        for stored in await job_store.list_jobs(before_the_expiry)
    }
    assert set(remaining) == {"long-unseen", "still-fresh"}
    # Deleted first, so the refetched Listing comes back as a new Job first seen now.
    assert remaining["long-unseen"].first_seen_at == NOW


async def test_a_fetched_listing_that_has_already_expired_is_not_stored(
    make_listing: MakeListing,
) -> None:
    job_store = InMemoryJobStore()
    expired = make_listing(source_job_id="expired", expires_at=NOW - timedelta(minutes=1))
    open_listing = make_listing(source_job_id="open", expires_at=NOW + timedelta(days=7))
    adapter = FakeAdapter("himalayas", (expired, open_listing))

    result = await run_search(KEYWORDS, [adapter], job_store, clock_at(NOW), UNSEEN_JOB_RETENTION)

    assert [stored.job.listings[0] for stored in result.jobs] == [open_listing]
    assert [stored.job.listings[0] for stored in await job_store.list_jobs(NOW)] == [open_listing]


async def test_a_failing_source_is_logged_with_its_cause(caplog: pytest.LogCaptureFixture) -> None:
    await run_search(
        KEYWORDS,
        [FailingAdapter("broken")],
        InMemoryJobStore(),
        clock_at(NOW),
        UNSEEN_JOB_RETENTION,
    )

    [record] = caplog.records
    assert record.levelname == "WARNING"
    assert "broken" in record.getMessage()
    assert record.exc_info is not None
