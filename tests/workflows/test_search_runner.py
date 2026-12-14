"""The background runner: starts, resumes, interrupts and shuts down Searches, one at a time."""

import asyncio
from contextlib import AbstractAsyncContextManager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone

import psycopg
import pytest
from ranking_fakes import match_scoring
from search_fakes import (
    NOW,
    PROFILE,
    PROFILE_SENTINEL,
    ConstantJudge,
    CountingSourceAdapter,
    search_services,
)
from sqlalchemy.exc import OperationalError

from jobler.contexts.candidate.profile import Profile
from jobler.contexts.candidate.profile_store import InMemoryProfileStore
from jobler.contexts.job_discovery.filters import Filters
from jobler.contexts.job_discovery.in_memory_search_store import InMemorySearchStore
from jobler.contexts.job_discovery.job import Job
from jobler.contexts.job_discovery.search_store import (
    InterruptionReason,
    SearchAlreadyRunning,
    SearchLocked,
    SearchStatus,
    StoredSearch,
)
from jobler.contexts.matching.match import Match
from jobler.infrastructure.langgraph_runner import in_memory_workflow_runner
from jobler.infrastructure.structured_llm import LlmUnavailable
from jobler.workflows.search_events import (
    AttemptStarted,
    JobJudged,
    JobsRanked,
    SearchCompleted,
    SearchEventBroker,
    SearchInterrupted,
    SearchSnapshot,
    SourceFetched,
    search_progress,
)
from jobler.workflows.search_graph import SearchServices, search_workflow
from jobler.workflows.search_runner import (
    BackgroundSearchRunner,
    NoProfileSaved,
    SearchAlreadyCompleted,
    SearchNotFound,
    SearchNotResumable,
    UnknownSources,
    checkpoint_thread_id,
    interruption_reason_for,
)

WAIT_SECONDS = 5


@dataclass
class GatedJudge:
    """Scores 70 once its gate opens, so a test can act while the Search is running."""

    gate: asyncio.Event = field(default_factory=asyncio.Event)

    async def judge(self, profile: Profile, job: Job) -> Match:  # noqa: ARG002 - the Protocol's signature
        await self.gate.wait()
        return match_scoring(70)


@dataclass
class FailingThenGatedJudge:
    """Fails as an unreachable model until its failures run out, then answers like GatedJudge.

    The first Search it judges is interrupted with a checkpoint; the next one waits on the gate.
    """

    failures_left: int = 3
    gate: asyncio.Event = field(default_factory=asyncio.Event)

    async def judge(self, profile: Profile, job: Job) -> Match:  # noqa: ARG002 - the Protocol's signature
        if self.failures_left:
            self.failures_left -= 1
            message = "down"
            raise LlmUnavailable(message)
        await self.gate.wait()
        return match_scoring(70)


@dataclass
class Harness:
    services: SearchServices
    broker: SearchEventBroker
    runner: BackgroundSearchRunner


async def harness(services: SearchServices, profile: Profile | None = PROFILE) -> Harness:
    profile_store = InMemoryProfileStore()
    if profile is not None:
        await profile_store.save(profile)
    broker = SearchEventBroker()
    workflow_runner = in_memory_workflow_runner(
        search_workflow(services), retry_initial_interval_seconds=0
    )
    runner = BackgroundSearchRunner(workflow_runner, services, profile_store, broker)
    return Harness(services=services, broker=broker, runner=runner)


async def wait_until_finished(test_harness: Harness, search_id: int) -> StoredSearch:
    """The Search once it is no longer running, and its run lock has been freed."""
    search_store = test_harness.services.search_store
    async with asyncio.timeout(WAIT_SECONDS):
        while True:
            search = await search_store.get(search_id)
            assert search is not None
            if search.status is not SearchStatus.RUNNING:
                with suppress(SearchLocked):
                    async with search_store.hold_run_lock(search_id):
                        return search
            await asyncio.sleep(0.01)


async def test_start_without_a_profile_is_refused() -> None:
    test_harness = await harness(search_services(), profile=None)

    with pytest.raises(NoProfileSaved):
        await test_harness.runner.start(Filters())

    assert await test_harness.services.search_store.running_search_id() is None


async def test_a_started_search_runs_in_the_background_to_completion() -> None:
    test_harness = await harness(search_services())

    search_id = await test_harness.runner.start(Filters())
    search = await wait_until_finished(test_harness, search_id)

    assert search.status is SearchStatus.COMPLETED
    assert search.remote_excluded_by_profile is False
    assert search.started_at == NOW


async def test_a_second_start_while_one_runs_is_refused_with_the_running_id() -> None:
    judge = GatedJudge()
    test_harness = await harness(search_services(judge=judge))
    running_id = await test_harness.runner.start(Filters())

    with pytest.raises(SearchAlreadyRunning) as refusal:
        await test_harness.runner.start(Filters())

    assert refusal.value.running_search_id == running_id
    judge.gate.set()
    await wait_until_finished(test_harness, running_id)


async def test_a_failing_node_interrupts_the_search_and_a_resume_finishes_it() -> None:
    adapter = CountingSourceAdapter()
    judge = ConstantJudge(errors_before_answering=[LlmUnavailable("down") for _ in range(3)])
    test_harness = await harness(search_services(source_adapters=[adapter], judge=judge))
    search_id = await test_harness.runner.start(Filters())
    interrupted = await wait_until_finished(test_harness, search_id)

    await test_harness.runner.resume(search_id)
    completed = await wait_until_finished(test_harness, search_id)

    assert interrupted.status is SearchStatus.INTERRUPTED
    assert interrupted.interruption_reason is InterruptionReason.MODEL_UNREACHABLE
    assert completed.status is SearchStatus.COMPLETED
    assert set(adapter.fetch_counts.values()) == {1}


async def test_an_interruption_is_published() -> None:
    judge = ConstantJudge(errors_before_answering=[LlmUnavailable("down") for _ in range(3)])
    test_harness = await harness(search_services(judge=judge))

    search_id = await test_harness.runner.start(Filters())
    async with test_harness.broker.subscribe(search_id) as events:
        received = [event async for event in events]

    assert received[-1] == SearchInterrupted(InterruptionReason.MODEL_UNREACHABLE)


async def test_transient_errors_are_retried_before_interrupting() -> None:
    judge = ConstantJudge(errors_before_answering=[LlmUnavailable("down") for _ in range(2)])
    test_harness = await harness(search_services(judge=judge))

    search_id = await test_harness.runner.start(Filters())
    search = await wait_until_finished(test_harness, search_id)

    assert search.status is SearchStatus.COMPLETED


async def test_an_unexpected_error_interrupts_with_reason_unexpected_and_logs_no_profile_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    judge = ConstantJudge(errors_before_answering=[RuntimeError("a bug")])
    test_harness = await harness(search_services(judge=judge))

    search_id = await test_harness.runner.start(Filters())
    search = await wait_until_finished(test_harness, search_id)

    assert search.interruption_reason is InterruptionReason.UNEXPECTED
    assert "RuntimeError: a bug" in caplog.text
    assert PROFILE_SENTINEL not in caplog.text


async def test_a_store_outage_interrupts_with_reason_store_unreachable() -> None:
    outage = OperationalError("SELECT 1", {}, Exception("connection refused"))
    judge = ConstantJudge(errors_before_answering=[outage for _ in range(3)])
    test_harness = await harness(search_services(judge=judge))

    search_id = await test_harness.runner.start(Filters())
    search = await wait_until_finished(test_harness, search_id)

    assert search.interruption_reason is InterruptionReason.STORE_UNREACHABLE


async def test_startup_marks_a_running_search_interrupted_restarted() -> None:
    test_harness = await harness(search_services())
    search_store = test_harness.services.search_store
    orphan_id = await search_store.create(
        Filters(), remote_excluded_by_profile=False, started_at=NOW
    )

    await test_harness.runner.interrupt_orphans()

    orphan = await search_store.get(orphan_id)
    assert orphan is not None
    assert orphan.status is SearchStatus.INTERRUPTED
    assert orphan.interruption_reason is InterruptionReason.RESTARTED


async def test_startup_leaves_a_search_alone_whose_lock_is_held() -> None:
    test_harness = await harness(search_services())
    search_store = test_harness.services.search_store
    search_id = await search_store.create(
        Filters(), remote_excluded_by_profile=False, started_at=NOW
    )

    async with search_store.hold_run_lock(search_id):
        await test_harness.runner.interrupt_orphans()

    search = await search_store.get(search_id)
    assert search is not None
    assert search.status is SearchStatus.RUNNING


async def test_resume_of_a_completed_search_is_refused() -> None:
    test_harness = await harness(search_services())
    search_id = await test_harness.runner.start(Filters())
    await wait_until_finished(test_harness, search_id)

    with pytest.raises(SearchAlreadyCompleted):
        await test_harness.runner.resume(search_id)


async def test_resume_of_an_unknown_search_is_refused() -> None:
    test_harness = await harness(search_services())

    with pytest.raises(SearchNotFound):
        await test_harness.runner.resume(404)


async def test_resume_while_another_search_runs_is_refused() -> None:
    judge = FailingThenGatedJudge()
    test_harness = await harness(search_services(judge=judge))
    interrupted_id = await test_harness.runner.start(Filters())
    await wait_until_finished(test_harness, interrupted_id)
    running_id = await test_harness.runner.start(Filters())

    with pytest.raises(SearchAlreadyRunning):
        await test_harness.runner.resume(interrupted_id)

    judge.gate.set()
    await wait_until_finished(test_harness, running_id)


async def test_shutdown_marks_the_running_search_interrupted_shutdown() -> None:
    test_harness = await harness(search_services(judge=GatedJudge()))
    search_id = await test_harness.runner.start(Filters())
    await asyncio.sleep(0.05)

    await test_harness.runner.shutdown()

    search = await test_harness.services.search_store.get(search_id)
    assert search is not None
    assert search.status is SearchStatus.INTERRUPTED
    assert search.interruption_reason is InterruptionReason.SHUTDOWN


async def test_shutdown_with_no_search_running_does_nothing() -> None:
    test_harness = await harness(search_services())

    await test_harness.runner.shutdown()


async def test_a_client_disconnect_does_not_cancel_the_search() -> None:
    judge = GatedJudge()
    test_harness = await harness(search_services(judge=judge))
    services = test_harness.services
    search_id = await test_harness.runner.start(Filters())
    progress = search_progress(
        search_id, services.search_store, services.job_store, test_harness.broker
    )

    await anext(progress)
    await progress.aclose()
    judge.gate.set()
    search = await wait_until_finished(test_harness, search_id)

    assert search.status is SearchStatus.COMPLETED


async def test_progress_streams_snapshot_attempt_source_ranked_judged_completed_in_order() -> None:
    judge = GatedJudge()
    test_harness = await harness(search_services(judge=judge))
    services = test_harness.services
    search_id = await test_harness.runner.start(Filters())
    progress = search_progress(
        search_id, services.search_store, services.job_store, test_harness.broker
    )

    snapshot = await anext(progress)
    judge.gate.set()
    events = [snapshot, *[event async for event in progress]]

    event_types = [type(event) for event in events]
    judged_count = event_types.count(JobJudged)
    assert judged_count > 0
    assert event_types == [
        SearchSnapshot,
        AttemptStarted,
        SourceFetched,
        JobsRanked,
        *[JobJudged] * judged_count,
        SearchCompleted,
    ]


async def test_a_start_clears_a_running_search_no_process_advances() -> None:
    test_harness = await harness(search_services())
    search_store = test_harness.services.search_store
    stale_id = await search_store.create(
        Filters(), remote_excluded_by_profile=False, started_at=NOW
    )

    search_id = await test_harness.runner.start(Filters())
    await wait_until_finished(test_harness, search_id)

    stale = await search_store.get(stale_id)
    assert stale is not None
    assert stale.interruption_reason is InterruptionReason.RESTARTED


class UnlockableSearchStore(InMemorySearchStore):
    """A store whose run lock cannot be taken, as when the database drops between two calls."""

    def hold_run_lock(self, search_id: int) -> AbstractAsyncContextManager[None]:  # noqa: ARG002
        statement = "SELECT pg_try_advisory_lock"
        raise OperationalError(statement, {}, Exception("connection lost"))


async def test_a_start_that_fails_after_creating_the_search_leaves_it_interrupted() -> None:
    search_store = UnlockableSearchStore()
    test_harness = await harness(search_services(search_store=search_store))

    with pytest.raises(OperationalError):
        await test_harness.runner.start(Filters())

    [summary] = await search_store.list_searches(strong_match_score=60)
    assert summary.search.status is SearchStatus.INTERRUPTED
    assert summary.search.interruption_reason is InterruptionReason.STORE_UNREACHABLE


class RefusingToRunSearchStore(InMemorySearchStore):
    """A store that refuses to mark a Search running, as when another one just started."""

    async def mark_running(self, search_id: int) -> None:  # noqa: ARG002
        raise SearchAlreadyRunning(99)


async def test_a_resume_that_fails_after_taking_the_lock_frees_it() -> None:
    search_store = RefusingToRunSearchStore()
    judge = ConstantJudge(errors_before_answering=[LlmUnavailable("down") for _ in range(3)])
    test_harness = await harness(search_services(search_store=search_store, judge=judge))
    search_id = await test_harness.runner.start(Filters())
    await wait_until_finished(test_harness, search_id)

    with pytest.raises(SearchAlreadyRunning):
        await test_harness.runner.resume(search_id)

    async with search_store.hold_run_lock(search_id):
        pass


def test_a_driver_level_database_error_is_a_store_outage() -> None:
    driver_error = psycopg.OperationalError("connection refused")

    assert interruption_reason_for(driver_error) is InterruptionReason.STORE_UNREACHABLE


async def test_a_sources_filter_naming_no_known_source_is_refused() -> None:
    test_harness = await harness(search_services())

    with pytest.raises(UnknownSources) as refusal:
        await test_harness.runner.start(Filters(sources=("himalaya",)))

    assert refusal.value.known_sources == ("himalayas",)
    assert await test_harness.services.search_store.list_searches(strong_match_score=60) == ()


async def test_a_search_with_no_checkpoint_is_not_resumable() -> None:
    test_harness = await harness(search_services())
    search_store = test_harness.services.search_store
    search_id = await search_store.create(
        Filters(), remote_excluded_by_profile=False, started_at=NOW
    )
    await search_store.mark_interrupted(search_id, InterruptionReason.STORE_UNREACHABLE)

    with pytest.raises(SearchNotResumable):
        await test_harness.runner.resume(search_id)

    search = await search_store.get(search_id)
    assert search is not None
    assert search.status is SearchStatus.INTERRUPTED
    async with search_store.hold_run_lock(search_id):
        pass


class UnreadableResultSearchStore(InMemorySearchStore):
    """A store that runs a Search to completion, then cannot read its result."""

    async def previous_completed_finished_at(self, search_id: int) -> datetime | None:  # noqa: ARG002
        statement = "SELECT max(finished_at)"
        raise OperationalError(statement, {}, Exception("connection lost"))


async def test_a_completed_search_whose_result_cannot_be_read_ends_its_streams() -> None:
    judge = GatedJudge()
    search_store = UnreadableResultSearchStore()
    test_harness = await harness(search_services(judge=judge, search_store=search_store))
    search_id = await test_harness.runner.start(Filters())

    async with test_harness.broker.subscribe(search_id) as events:
        judge.gate.set()
        async with asyncio.timeout(WAIT_SECONDS):
            received = [type(event) async for event in events]

    search = await wait_until_finished(test_harness, search_id)
    assert search.status is SearchStatus.COMPLETED
    assert SearchCompleted not in received
    assert SearchInterrupted not in received


def test_two_searches_with_the_same_id_never_share_checkpoints() -> None:
    first = checkpoint_thread_id(1, NOW)
    second = checkpoint_thread_id(1, NOW + timedelta(days=1))

    assert first != second


def test_the_checkpoint_thread_is_the_same_for_one_instant_in_any_time_zone() -> None:
    in_utc = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
    in_dubai = in_utc.astimezone(timezone(timedelta(hours=4)))

    assert checkpoint_thread_id(1, in_utc) == checkpoint_thread_id(1, in_dubai)
