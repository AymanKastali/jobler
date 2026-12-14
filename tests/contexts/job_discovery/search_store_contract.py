"""The contract every Search Store meets, run by each store's test module.

A store's test module subclasses SearchStoreContract in a class named Test..., and provides a
`search_store` fixture that returns an empty store, and a `job_store` fixture on the same database.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from ranking_fakes import match_scoring
from search_fakes import create_running_search

from jobler.contexts.job_discovery.filters import Filters
from jobler.contexts.job_discovery.job_store import JobStore
from jobler.contexts.job_discovery.listing import Listing
from jobler.contexts.job_discovery.query_plan import QueryPlan
from jobler.contexts.job_discovery.search_store import (
    InterruptionReason,
    PlannedAttempt,
    SearchAlreadyRunning,
    SearchAttempt,
    SearchLocked,
    SearchStatus,
    SearchStore,
)
from jobler.contexts.job_discovery.source_adapter import SourceQuery

type MakeListing = Callable[..., Listing]

STARTED_AT = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
FILTERS = Filters(countries=("DE",), min_match_score=50)
ATTEMPT = PlannedAttempt(
    query_plan=QueryPlan(titles=("Backend Engineer",), keywords=("Python",)),
    queries=(SourceQuery(("Backend Engineer",)),),
    used_fallback_plan=False,
)


async def job_ids(job_store: JobStore, make_listing: MakeListing, count: int) -> list[int]:
    """Store count Jobs, so Search Matches can name them, and return their IDs."""
    listings = [make_listing(source_job_id=f"job-{number}") for number in range(count)]
    stored_jobs = await job_store.save_listings(listings, STARTED_AT)
    return [stored.id for stored in stored_jobs]


async def completed_search(search_store: SearchStore, started_at: datetime) -> int:
    search_id = await create_running_search(
        search_store, Filters(), remote_excluded_by_profile=False, started_at=started_at
    )
    await search_store.mark_completed(search_id, started_at + timedelta(minutes=5))
    return search_id


class SearchStoreContract:
    """The promises of a Search Store, checked against an empty store."""

    async def test_a_new_search_is_running_with_its_filters_and_start_time(
        self, search_store: SearchStore
    ) -> None:
        search_id = await create_running_search(
            search_store, FILTERS, remote_excluded_by_profile=True, started_at=STARTED_AT
        )

        search = await search_store.get(search_id)

        assert search is not None
        assert search.status is SearchStatus.RUNNING
        assert search.interruption_reason is None
        assert search.filters == FILTERS
        assert search.remote_excluded_by_profile is True
        assert (search.started_at, search.finished_at) == (STARTED_AT, None)
        assert (search.attempts, search.shortlist_job_ids) == ((), ())
        assert await search_store.running_search_id() == search_id

    async def test_an_unknown_search_is_none(self, search_store: SearchStore) -> None:
        assert await search_store.get(404) is None

    async def test_a_second_running_search_is_refused_with_the_running_id(
        self, search_store: SearchStore
    ) -> None:
        running_id = await create_running_search(
            search_store, Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
        )

        with pytest.raises(SearchAlreadyRunning) as refusal:
            await create_running_search(
                search_store, Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
            )

        assert refusal.value.running_search_id == running_id

    async def test_recording_an_attempt_twice_keeps_one_entry(
        self, search_store: SearchStore
    ) -> None:
        search_id = await create_running_search(
            search_store, Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
        )
        broader = ATTEMPT.model_copy(update={"used_fallback_plan": True})

        await search_store.record_attempt(search_id, 1, ATTEMPT)
        await search_store.record_attempt(search_id, 1, ATTEMPT)
        await search_store.record_attempt(search_id, 2, broader)
        await search_store.record_attempt(search_id, 2, broader)

        search = await search_store.get(search_id)
        assert search is not None
        assert search.attempts == (
            SearchAttempt.recorded(ATTEMPT, ()),
            SearchAttempt.recorded(broader, ()),
        )

    async def test_failed_sources_are_kept_per_attempt(self, search_store: SearchStore) -> None:
        search_id = await create_running_search(
            search_store, Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
        )
        await search_store.record_attempt(search_id, 1, ATTEMPT)
        await search_store.record_attempt(search_id, 2, ATTEMPT)

        await search_store.record_failed_sources(search_id, 2, ["broken"])
        await search_store.record_attempt(search_id, 2, ATTEMPT)

        search = await search_store.get(search_id)
        assert search is not None
        assert [attempt.failed_sources for attempt in search.attempts] == [(), ("broken",)]

    async def test_the_shortlist_is_kept_in_order(self, search_store: SearchStore) -> None:
        search_id = await create_running_search(
            search_store, Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
        )

        await search_store.record_shortlist(search_id, [3, 1, 2])

        search = await search_store.get(search_id)
        assert search is not None
        assert search.shortlist_job_ids == (3, 1, 2)

    async def test_matches_come_best_first_unscored_last_one_per_job(
        self, search_store: SearchStore, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        first, second, third = await job_ids(job_store, make_listing, 3)
        search_id = await create_running_search(
            search_store, Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
        )

        await search_store.save_match(search_id, first, match_scoring(40), 1)
        await search_store.save_match(search_id, second, None, 2)
        await search_store.save_match(search_id, first, match_scoring(80), 1)
        await search_store.save_match(search_id, third, match_scoring(70), 3)

        matches = await search_store.matches(search_id)
        assert [(each.job_id, each.match) for each in matches] == [
            (first, match_scoring(80)),
            (third, match_scoring(70)),
            (second, None),
        ]

    async def test_rank_matches_persists_the_read_order(
        self, search_store: SearchStore, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        first, second = await job_ids(job_store, make_listing, 2)
        search_id = await create_running_search(
            search_store, Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
        )
        await search_store.save_match(search_id, first, match_scoring(70), 1)
        await search_store.save_match(search_id, second, match_scoring(70), 2)
        await search_store.rank_matches(search_id)
        # A later equal score would sort by rank, which now holds the read order.
        await search_store.save_match(search_id, first, match_scoring(70), 3)

        matches = await search_store.matches(search_id)

        assert [each.job_id for each in matches] == [second, first]

    async def test_list_searches_newest_first_with_strong_match_counts(
        self, search_store: SearchStore, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        strong, weak = await job_ids(job_store, make_listing, 2)
        older = await completed_search(search_store, STARTED_AT)
        newer = await create_running_search(
            search_store,
            Filters(),
            remote_excluded_by_profile=False,
            started_at=STARTED_AT + timedelta(hours=1),
        )
        await search_store.save_match(newer, strong, match_scoring(60), 1)
        await search_store.save_match(newer, weak, match_scoring(59), 2)

        summaries = await search_store.list_searches(strong_match_score=60)

        assert [(summary.search.id, summary.strong_match_count) for summary in summaries] == [
            (newer, 1),
            (older, 0),
        ]

    async def test_previous_completed_finished_at_ignores_running_and_interrupted_searches(
        self, search_store: SearchStore
    ) -> None:
        await completed_search(search_store, STARTED_AT)
        interrupted = await create_running_search(
            search_store,
            Filters(),
            remote_excluded_by_profile=False,
            started_at=STARTED_AT + timedelta(hours=1),
        )
        await search_store.mark_interrupted(interrupted, InterruptionReason.RESTARTED)
        current = await create_running_search(
            search_store,
            Filters(),
            remote_excluded_by_profile=False,
            started_at=STARTED_AT + timedelta(hours=2),
        )

        assert await search_store.previous_completed_finished_at(current) == STARTED_AT + timedelta(
            minutes=5
        )

    async def test_the_first_search_has_no_previous_completed_one(
        self, search_store: SearchStore
    ) -> None:
        search_id = await create_running_search(
            search_store, Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
        )

        assert await search_store.previous_completed_finished_at(search_id) is None

    async def test_marking_a_second_search_running_is_refused(
        self, search_store: SearchStore
    ) -> None:
        interrupted_id = await create_running_search(
            search_store, Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
        )
        await search_store.mark_interrupted(interrupted_id, InterruptionReason.RESTARTED)
        running_id = await create_running_search(
            search_store, Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
        )

        with pytest.raises(SearchAlreadyRunning) as refusal:
            await search_store.mark_running(interrupted_id)

        assert refusal.value.running_search_id == running_id

    async def test_status_moves_running_interrupted_running_completed(
        self, search_store: SearchStore
    ) -> None:
        finished_at = STARTED_AT + timedelta(minutes=5)
        search_id = await create_running_search(
            search_store, Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
        )

        await search_store.mark_interrupted(search_id, InterruptionReason.MODEL_UNREACHABLE)
        interrupted = await search_store.get(search_id)
        assert await search_store.running_search_id() is None
        await search_store.mark_running(search_id)
        running = await search_store.get(search_id)
        await search_store.mark_completed(search_id, finished_at)
        completed = await search_store.get(search_id)

        assert interrupted is not None
        assert interrupted.status is SearchStatus.INTERRUPTED
        assert interrupted.interruption_reason is InterruptionReason.MODEL_UNREACHABLE
        assert running is not None
        assert (running.status, running.interruption_reason) == (SearchStatus.RUNNING, None)
        assert completed is not None
        assert (completed.status, completed.finished_at) == (SearchStatus.COMPLETED, finished_at)

    async def test_the_run_lock_refuses_a_second_holder_and_frees_on_exit(
        self, search_store: SearchStore
    ) -> None:
        search_id = await create_running_search(
            search_store, Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
        )

        async with search_store.hold_run_lock(search_id):
            with pytest.raises(SearchLocked):
                async with search_store.hold_run_lock(search_id):
                    pass
        async with search_store.hold_run_lock(search_id):
            pass

    async def test_a_search_is_created_holding_its_run_lock_until_the_context_exits(
        self, search_store: SearchStore
    ) -> None:
        async with search_store.create_holding_run_lock(
            Filters(), remote_excluded_by_profile=False, started_at=STARTED_AT
        ) as search_id:
            assert await search_store.running_search_id() == search_id
            with pytest.raises(SearchLocked):
                async with search_store.hold_run_lock(search_id):
                    pass
        async with search_store.hold_run_lock(search_id):
            pass
