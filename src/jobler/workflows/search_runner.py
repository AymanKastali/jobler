"""Running Searches in the background: start, resume, interruption, orphans and shutdown.

A Search runs as an app-owned task, never inside an HTTP request, so a closed browser tab cancels
nothing. One Search runs at a time, and the runner holds the Search's run lock for the whole run, so
no two runners ever advance the same Search. A Search that stops early is marked interrupted with a
reason, never left running, and the Candidate resumes it from its last checkpoint.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, suppress
from typing import Protocol, cast

from jobler.contexts.candidate.profile import Profile
from jobler.contexts.candidate.profile_store import ProfileStore
from jobler.contexts.job_discovery.filters import Filters, remote_excluded_by_profile
from jobler.contexts.job_discovery.search_store import (
    InterruptionReason,
    SearchLocked,
    SearchStatus,
)
from jobler.infrastructure.database import STORE_UNREACHABLE_ERRORS
from jobler.infrastructure.embedder import EmbedderUnavailable
from jobler.infrastructure.structured_llm import LlmUnavailable
from jobler.infrastructure.workflow_runner import WorkflowRunner
from jobler.workflows.search_events import (
    SearchCompleted,
    SearchEvent,
    SearchEventBroker,
    SearchInterrupted,
)
from jobler.workflows.search_graph import SearchServices, SearchState
from jobler.workflows.search_results import read_search_result

_MODEL_UNREACHABLE_ERRORS = (LlmUnavailable, EmbedderUnavailable)

_logger = logging.getLogger(__name__)


class NoProfileSaved(Exception):
    """A Search ranks Jobs against the Profile, and none has been saved."""


class SearchNotFound(Exception):
    """There is no Search with this ID."""


class SearchAlreadyCompleted(Exception):
    """A completed Search is final, so there is nothing to resume."""


class SearchRunner(Protocol):
    """Starts and resumes Searches in the background, and cleans up after a stopped process."""

    async def start(self, filters: Filters) -> int:
        """Start a Search with the Filters and return its ID, without waiting for it to finish."""
        ...

    async def resume(self, search_id: int) -> None:
        """Continue an interrupted Search from its last checkpoint, without waiting for it."""
        ...

    async def interrupt_orphans(self) -> None:
        """Mark interrupted, with reason restarted, a Search a stopped process left running."""
        ...

    async def shutdown(self) -> None:
        """Stop the running Search, marking it interrupted with reason shutdown."""
        ...


def interruption_reason_for(error: Exception) -> InterruptionReason:
    """Why an error stopped a Search, as the Candidate is told it: never the error's message."""
    if isinstance(error, _MODEL_UNREACHABLE_ERRORS):
        return InterruptionReason.MODEL_UNREACHABLE
    if isinstance(error, STORE_UNREACHABLE_ERRORS):
        return InterruptionReason.STORE_UNREACHABLE
    return InterruptionReason.UNEXPECTED


class BackgroundSearchRunner:
    """Runs one Search at a time as an asyncio task, publishing its events to the broker."""

    def __init__(
        self,
        workflow_runner: WorkflowRunner[SearchState],
        services: SearchServices,
        profile_store: ProfileStore,
        broker: SearchEventBroker,
    ) -> None:
        self._workflow_runner = workflow_runner
        self._services = services
        self._profile_store = profile_store
        self._broker = broker
        self._running_task: asyncio.Task[None] | None = None

    async def start(self, filters: Filters) -> int:
        """Start a Search; the Profile is loaded first, so no Search starts without one.

        The store refuses a second running Search. A Search left running by a process that died
        is marked interrupted first, so it never blocks a new one.
        """
        profile = await self._saved_profile()
        await self.interrupt_orphans()
        is_remote_excluded = remote_excluded_by_profile(filters, profile.location_preferences)
        search_id = await self._services.search_store.create(
            filters,
            remote_excluded_by_profile=is_remote_excluded,
            started_at=self._services.clock(),
        )
        try:
            run_lock = await self._take_run_lock(search_id)
        except Exception as error:
            # Nothing will advance the Search, so it must not stay running.
            await self._mark_interrupted(search_id, interruption_reason_for(error))
            raise
        initial_state = SearchState(search_id=search_id, profile=profile, filters=filters)
        events = self._workflow_runner.run(str(search_id), initial_state)
        self._spawn(search_id, events, run_lock)
        return search_id

    async def _saved_profile(self) -> Profile:
        profile = await self._profile_store.load()
        if profile is None:
            message = "no Profile has been saved"
            raise NoProfileSaved(message)
        return profile

    async def resume(self, search_id: int) -> None:
        """Resume an interrupted Search; it keeps the Profile snapshot it started with.

        The store refuses to mark it running while another Search runs.
        """
        await self.interrupt_orphans()
        search_store = self._services.search_store
        search = await search_store.get(search_id)
        if search is None:
            message = f"there is no Search {search_id}"
            raise SearchNotFound(message)
        if search.status is SearchStatus.COMPLETED:
            message = f"Search {search_id} has completed"
            raise SearchAlreadyCompleted(message)
        run_lock = await self._take_run_lock(search_id)
        try:
            await search_store.mark_running(search_id)
        except BaseException:
            await run_lock.aclose()
            raise
        events = self._workflow_runner.resume(str(search_id))
        self._spawn(search_id, events, run_lock)

    async def _take_run_lock(self, search_id: int) -> AsyncExitStack:
        """The Search's run lock, held until the returned stack closes; raises SearchLocked."""
        run_lock = AsyncExitStack()
        await run_lock.enter_async_context(self._services.search_store.hold_run_lock(search_id))
        return run_lock

    def _spawn(
        self, search_id: int, events: AsyncIterator[object], run_lock: AsyncExitStack
    ) -> None:
        self._running_task = asyncio.create_task(self._advance(search_id, events, run_lock))

    async def _advance(
        self, search_id: int, events: AsyncIterator[object], run_lock: AsyncExitStack
    ) -> None:
        """Relay the Search's events until it completes, or mark why it stopped.

        The run lock is freed before an interruption is written, so whoever sees the Search
        interrupted can resume it at once.
        """
        try:
            async with run_lock:
                await self._relay(search_id, events)
        except asyncio.CancelledError:
            await self._interrupt(search_id, InterruptionReason.SHUTDOWN)
            raise
        except Exception as error:
            # The traceback goes to the log only; the Search keeps just the reason.
            _logger.exception("Search %s stopped", search_id)
            await self._interrupt(search_id, interruption_reason_for(error))
            return
        await self._announce_completion(search_id)

    async def _relay(self, search_id: int, events: AsyncIterator[object]) -> None:
        async for event in events:
            # The search graph's nodes emit nothing but SearchEvents.
            self._broker.publish(search_id, cast("SearchEvent", event))

    async def _interrupt(self, search_id: int, reason: InterruptionReason) -> None:
        await self._mark_interrupted(search_id, reason)
        self._broker.publish(search_id, SearchInterrupted(reason))

    async def _mark_interrupted(self, search_id: int, reason: InterruptionReason) -> None:
        try:
            await self._services.search_store.mark_interrupted(search_id, reason)
        except STORE_UNREACHABLE_ERRORS:
            # The Search stays running in the store until the next start, resume or startup
            # finds its run lock free and marks it restarted.
            _logger.warning("Search %s could not be marked interrupted", search_id, exc_info=True)

    async def _announce_completion(self, search_id: int) -> None:
        result = await read_search_result(
            search_id, self._services.search_store, self._services.job_store
        )
        if result is not None:
            self._broker.publish(search_id, SearchCompleted(result))

    async def interrupt_orphans(self) -> None:
        """Mark a running Search whose run lock is free as interrupted, reason restarted.

        A runner holds the lock for as long as it advances a Search, so a free lock means no
        runner does: its process died, or the store failed while it stopped. A held lock means a
        live runner owns the Search, and it is left alone.
        """
        search_store = self._services.search_store
        running_id = await search_store.running_search_id()
        if running_id is None:
            return
        with suppress(SearchLocked):
            async with search_store.hold_run_lock(running_id):
                await search_store.mark_interrupted(running_id, InterruptionReason.RESTARTED)

    async def shutdown(self) -> None:
        running_task = self._running_task
        if running_task is None or running_task.done():
            return
        running_task.cancel()
        with suppress(asyncio.CancelledError):
            await running_task
