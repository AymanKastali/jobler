"""Progress events: the broker fans them out, and the progress stream starts with a snapshot."""

import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime

import pytest
from ranking_fakes import match_scoring
from search_fakes import create_running_search

from jobler.contexts.job_discovery.filters import Filters
from jobler.contexts.job_discovery.in_memory_job_store import InMemoryJobStore
from jobler.contexts.job_discovery.in_memory_search_store import InMemorySearchStore
from jobler.contexts.job_discovery.listing import Listing
from jobler.contexts.job_discovery.query_plan import QueryPlan
from jobler.contexts.job_discovery.search_store import (
    InterruptionReason,
    SearchAttempt,
)
from jobler.contexts.job_discovery.source_adapter import SourceQuery
from jobler.workflows.search_events import (
    SUBSCRIBER_QUEUE_SIZE,
    JobJudged,
    SearchCompleted,
    SearchEvent,
    SearchEventBroker,
    SearchInterrupted,
    SearchSnapshot,
    SourceFetched,
    search_progress,
)
from jobler.workflows.search_results import read_search_result

type MakeListing = Callable[..., Listing]

STARTED_AT = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
SEARCH_ID = 1


def fetched(listing_count: int) -> SourceFetched:
    return SourceFetched(source="himalayas", attempt=1, listing_count=listing_count)


async def read_all(events: AsyncIterator[SearchEvent]) -> list[SearchEvent]:
    return [event async for event in events]


async def test_every_subscriber_gets_every_event_in_order() -> None:
    broker = SearchEventBroker()
    terminal = SearchInterrupted(reason=InterruptionReason.SHUTDOWN)

    async with (
        broker.subscribe(SEARCH_ID) as first,
        broker.subscribe(SEARCH_ID) as second,
    ):
        for event in (fetched(1), fetched(2), terminal):
            broker.publish(SEARCH_ID, event)
        first_events, second_events = await asyncio.gather(read_all(first), read_all(second))

    assert first_events == second_events == [fetched(1), fetched(2), terminal]


async def test_events_of_another_search_never_arrive() -> None:
    broker = SearchEventBroker()
    terminal = SearchInterrupted(reason=InterruptionReason.SHUTDOWN)

    async with broker.subscribe(SEARCH_ID) as events:
        broker.publish(SEARCH_ID + 1, fetched(9))
        broker.publish(SEARCH_ID, terminal)

        assert await read_all(events) == [terminal]


async def test_a_subscriber_that_leaves_does_not_affect_another() -> None:
    broker = SearchEventBroker()
    terminal = SearchInterrupted(reason=InterruptionReason.SHUTDOWN)

    async with broker.subscribe(SEARCH_ID) as staying:
        async with broker.subscribe(SEARCH_ID):
            broker.publish(SEARCH_ID, fetched(1))
        broker.publish(SEARCH_ID, fetched(2))
        broker.publish(SEARCH_ID, terminal)

        assert await read_all(staying) == [fetched(1), fetched(2), terminal]


async def test_a_full_subscriber_is_dropped_and_publishing_goes_on() -> None:
    broker = SearchEventBroker()
    events_to_publish = [fetched(number) for number in range(SUBSCRIBER_QUEUE_SIZE + 1)]
    terminal = SearchInterrupted(reason=InterruptionReason.SHUTDOWN)

    async with (
        broker.subscribe(SEARCH_ID) as slow,
        broker.subscribe(SEARCH_ID) as reading,
    ):
        received: list[SearchEvent] = []
        for event in events_to_publish:
            broker.publish(SEARCH_ID, event)
            received.append(await anext(reading))
        broker.publish(SEARCH_ID, terminal)
        received.extend(await read_all(reading))

        assert await read_all(slow) == []
    assert received == [*events_to_publish, terminal]


@pytest.fixture
async def search_store() -> InMemorySearchStore:
    store = InMemorySearchStore()
    await create_running_search(
        store, Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
    )
    return store


async def test_ending_the_streams_ends_every_subscriber_without_a_terminal_event() -> None:
    broker = SearchEventBroker()

    async with broker.subscribe(1) as first, broker.subscribe(1) as second:
        broker.end_streams(1)
        received = [event async for event in first] + [event async for event in second]

    assert received == []


async def test_progress_of_a_completed_search_is_its_snapshot_then_its_result(
    search_store: InMemorySearchStore,
) -> None:
    job_store = InMemoryJobStore()
    await search_store.mark_completed(SEARCH_ID, STARTED_AT)
    result = await read_search_result(SEARCH_ID, search_store, job_store)

    progress = search_progress(SEARCH_ID, search_store, job_store, SearchEventBroker())

    assert await read_all(progress) == [SearchSnapshot(result), SearchCompleted(result)]


async def test_progress_of_an_interrupted_search_is_its_snapshot_then_its_reason(
    search_store: InMemorySearchStore,
) -> None:
    job_store = InMemoryJobStore()
    await search_store.mark_interrupted(SEARCH_ID, InterruptionReason.RESTARTED)
    result = await read_search_result(SEARCH_ID, search_store, job_store)

    progress = search_progress(SEARCH_ID, search_store, job_store, SearchEventBroker())

    assert await read_all(progress) == [
        SearchSnapshot(result),
        SearchInterrupted(InterruptionReason.RESTARTED),
    ]


async def test_progress_of_an_unknown_search_is_empty() -> None:
    progress = search_progress(404, InMemorySearchStore(), InMemoryJobStore(), SearchEventBroker())

    assert await read_all(progress) == []


async def test_a_late_subscriber_gets_a_snapshot_of_what_came_before(
    search_store: InMemorySearchStore, make_listing: MakeListing
) -> None:
    job_store = InMemoryJobStore()
    first, second = await job_store.save_listings(
        [make_listing(source_job_id="a"), make_listing(source_job_id="b")], STARTED_AT
    )
    attempt = SearchAttempt(
        query_plan=QueryPlan(titles=("Backend Engineer",)),
        queries=(SourceQuery(("Backend Engineer",)),),
        used_fallback_plan=False,
    )
    await search_store.record_attempt(SEARCH_ID, 1, attempt)
    await search_store.save_match(SEARCH_ID, first.id, match_scoring(80), 1)
    await search_store.save_match(SEARCH_ID, second.id, match_scoring(60), 2)
    broker = SearchEventBroker()

    progress = search_progress(SEARCH_ID, search_store, job_store, broker)
    snapshot = await anext(progress)
    await progress.aclose()

    assert isinstance(snapshot, SearchSnapshot)
    assert snapshot.result.search.attempts == (attempt,)
    assert [ranked.stored_job.id for ranked in snapshot.result.ranked_jobs] == [
        first.id,
        second.id,
    ]


async def test_progress_relays_events_and_ends_after_the_terminal_event(
    search_store: InMemorySearchStore,
) -> None:
    broker = SearchEventBroker()
    progress = search_progress(SEARCH_ID, search_store, InMemoryJobStore(), broker)
    await anext(progress)  # The snapshot; the subscription is open from here.
    judged = JobJudged(job_id=1, match=None)
    terminal = SearchInterrupted(InterruptionReason.MODEL_UNREACHABLE)

    broker.publish(SEARCH_ID, judged)
    broker.publish(SEARCH_ID, terminal)
    broker.publish(SEARCH_ID, fetched(1))

    assert await read_all(progress) == [judged, terminal]
