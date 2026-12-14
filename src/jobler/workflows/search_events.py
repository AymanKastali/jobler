"""A Search's progress events, the broker that fans them out, and the stream a client reads.

No event carries Profile text or an error's message: an interruption names only its reason.
"""

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass

from jobler.contexts.job_discovery.job_store import JobStore, StoredJob
from jobler.contexts.job_discovery.query_plan import QueryPlan
from jobler.contexts.job_discovery.search_store import (
    InterruptionReason,
    SearchStatus,
    SearchStore,
)
from jobler.contexts.job_discovery.source_adapter import SourceQuery
from jobler.contexts.matching.match import Match
from jobler.workflows.search_results import SearchResult, read_search_result

# A subscriber this many events behind is dropped, so a slow client never holds up the Search.
SUBSCRIBER_QUEUE_SIZE = 256


@dataclass(frozen=True)
class SearchSnapshot:
    """Everything a Search has so far; the first event every client receives."""

    result: SearchResult


@dataclass(frozen=True)
class AttemptStarted:
    attempt: int
    query_plan: QueryPlan
    queries: tuple[SourceQuery, ...]
    used_fallback_plan: bool


@dataclass(frozen=True)
class SourceFetched:
    source: str
    attempt: int
    listing_count: int


@dataclass(frozen=True)
class SourceFailed:
    source: str
    attempt: int


@dataclass(frozen=True)
class JobsRanked:
    """An attempt's Shortlist, best first, before the Judge scores it."""

    attempt: int
    shortlist: tuple[StoredJob, ...]


@dataclass(frozen=True)
class JobJudged:
    """One Job's Match, or None when the Judge's answer never fit."""

    job_id: int
    match: Match | None


@dataclass(frozen=True)
class Broadening:
    """Too few Strong Matches after an attempt, so the next one is planned wider."""

    attempt: int
    strong_match_count: int
    enough_strong_matches: int


@dataclass(frozen=True)
class SearchCompleted:
    result: SearchResult


@dataclass(frozen=True)
class SearchInterrupted:
    reason: InterruptionReason


type SearchEvent = (
    SearchSnapshot
    | AttemptStarted
    | SourceFetched
    | SourceFailed
    | JobsRanked
    | JobJudged
    | Broadening
    | SearchCompleted
    | SearchInterrupted
)
type EmitSearchEvent = Callable[[SearchEvent], None]

_TERMINAL_EVENT_TYPES = (SearchCompleted, SearchInterrupted)


class SearchEventBroker:
    """Fans each Search's events out to every subscriber of that Search, in process."""

    def __init__(self) -> None:
        self._subscriptions_by_search_id: dict[int, set[_Subscription]] = {}

    def publish(self, search_id: int, event: SearchEvent) -> None:
        """Hand the event to every subscriber without waiting; a full subscriber is dropped."""
        subscriptions = self._subscriptions_by_search_id.get(search_id, set())
        for subscription in list(subscriptions):
            delivered = subscription.offer(event)
            if not delivered:
                subscriptions.discard(subscription)

    def end_streams(self, search_id: int) -> None:
        """End every subscriber's stream of the Search, so each reconnects and reads it afresh.

        For when the Search has stopped but its terminal event could not be built.
        """
        subscriptions = self._subscriptions_by_search_id.get(search_id, set())
        for subscription in subscriptions:
            subscription.end_stream()

    def subscribe(self, search_id: int) -> AbstractAsyncContextManager[AsyncIterator[SearchEvent]]:
        """The Search's events from now on, ending after a terminal event; leaving unsubscribes."""
        return self._subscription(search_id)

    @asynccontextmanager
    async def _subscription(self, search_id: int) -> AsyncGenerator[AsyncIterator[SearchEvent]]:
        subscription = _Subscription()
        subscriptions = self._subscriptions_by_search_id.setdefault(search_id, set())
        subscriptions.add(subscription)
        try:
            yield subscription.events()
        finally:
            subscriptions.discard(subscription)
            if not subscriptions:
                self._subscriptions_by_search_id.pop(search_id, None)


async def search_progress(
    search_id: int, search_store: SearchStore, job_store: JobStore, broker: SearchEventBroker
) -> AsyncIterator[SearchEvent]:
    """A Search's snapshot, then its events until it completes or is interrupted.

    A finished Search yields its snapshot and its terminal event at once. The subscription opens
    before the snapshot is read, so nothing is missed; an event landing in between may arrive in
    the snapshot and again on its own, which is harmless because clients key Jobs by ID.
    """
    async with broker.subscribe(search_id) as events:
        result = await read_search_result(search_id, search_store, job_store)
        if result is None:
            return
        yield SearchSnapshot(result)
        search = result.search
        if search.status is SearchStatus.COMPLETED:
            yield SearchCompleted(result)
            return
        # A Search has an interruption reason exactly when it is interrupted.
        if search.interruption_reason is not None:
            yield SearchInterrupted(search.interruption_reason)
            return
        async for event in events:
            yield event


class _Subscription:
    """One subscriber's bounded queue of events, closed by an end-of-stream marker."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[SearchEvent | _EndOfStream] = asyncio.Queue(
            maxsize=SUBSCRIBER_QUEUE_SIZE
        )

    def offer(self, event: SearchEvent) -> bool:
        """Queue the event; when the queue is full, end this subscriber's stream instead."""
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            # The subscriber fell too far behind: what it has not read is dropped with it.
            self.end_stream()
            return False
        return True

    def end_stream(self) -> None:
        """End the stream at once, dropping the events not yet read."""
        while not self._queue.empty():
            self._queue.get_nowait()
        self._queue.put_nowait(_END_OF_STREAM)

    async def events(self) -> AsyncIterator[SearchEvent]:
        while True:
            event = await self._queue.get()
            if isinstance(event, _EndOfStream):
                return
            yield event
            if isinstance(event, _TERMINAL_EVENT_TYPES):
                return


class _EndOfStream:
    """The marker that ends a subscriber's stream before a terminal event."""


_END_OF_STREAM = _EndOfStream()
