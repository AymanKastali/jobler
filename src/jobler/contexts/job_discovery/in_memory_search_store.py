"""The in-memory Search Store, for tests: Searches in dicts, with IDs counted from 1."""

from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import count

from jobler.contexts.job_discovery.filters import Filters
from jobler.contexts.job_discovery.search_store import (
    InterruptionReason,
    PlannedAttempt,
    SearchAlreadyRunning,
    SearchAttempt,
    SearchLocked,
    SearchMatch,
    SearchStatus,
    SearchSummary,
    StoredSearch,
)
from jobler.contexts.matching.match import Match


class InMemorySearchStore:
    """Keeps Searches in dicts, with IDs counted from 1."""

    def __init__(self) -> None:
        self._searches: dict[int, StoredSearch] = {}
        self._planned_attempts: dict[int, tuple[PlannedAttempt, ...]] = {}
        self._failed_sources: dict[int, dict[int, tuple[str, ...]]] = {}
        self._ranked_matches: dict[int, dict[int, _RankedMatch]] = {}
        self._next_ids = count(start=1)
        self._locked_search_ids: set[int] = set()

    @asynccontextmanager
    async def create_holding_run_lock(
        self, filters: Filters, *, remote_excluded_by_profile: bool, started_at: datetime
    ) -> AsyncGenerator[int]:
        search_id = await self._create(
            filters, remote_excluded_by_profile=remote_excluded_by_profile, started_at=started_at
        )
        async with self.hold_run_lock(search_id):
            yield search_id

    async def _create(
        self, filters: Filters, *, remote_excluded_by_profile: bool, started_at: datetime
    ) -> int:
        await self._refuse_while_another_runs()
        search_id = next(self._next_ids)
        self._searches[search_id] = StoredSearch(
            id=search_id,
            status=SearchStatus.RUNNING,
            interruption_reason=None,
            filters=filters,
            attempts=(),
            shortlist_job_ids=(),
            remote_excluded_by_profile=remote_excluded_by_profile,
            started_at=started_at,
            finished_at=None,
        )
        self._planned_attempts[search_id] = ()
        self._failed_sources[search_id] = {}
        self._ranked_matches[search_id] = {}
        return search_id

    async def _refuse_while_another_runs(self) -> None:
        running_id = await self.running_search_id()
        if running_id is not None:
            raise SearchAlreadyRunning(running_id)

    async def get(self, search_id: int) -> StoredSearch | None:
        search = self._searches.get(search_id)
        if search is None:
            return None
        return replace(search, attempts=self._attempts(search_id))

    def _attempts(self, search_id: int) -> tuple[SearchAttempt, ...]:
        failed_sources_by_attempt = self._failed_sources[search_id]
        return tuple(
            SearchAttempt.recorded(
                planned_attempt, failed_sources_by_attempt.get(attempt_number, ())
            )
            for attempt_number, planned_attempt in enumerate(
                self._planned_attempts[search_id], start=1
            )
        )

    async def list_searches(self, strong_match_score: int) -> tuple[SearchSummary, ...]:
        newest_first = sorted(
            self._searches.values(), key=lambda search: (search.started_at, search.id), reverse=True
        )
        return tuple(
            SearchSummary(
                search=replace(search, attempts=self._attempts(search.id)),
                strong_match_count=self._strong_match_count(search.id, strong_match_score),
            )
            for search in newest_first
        )

    def _strong_match_count(self, search_id: int, strong_match_score: int) -> int:
        scores = [ranked.score for ranked in self._ranked_matches[search_id].values()]
        return sum(1 for score in scores if score is not None and score >= strong_match_score)

    async def running_search_id(self) -> int | None:
        for search in self._searches.values():
            if search.status is SearchStatus.RUNNING:
                return search.id
        return None

    async def record_attempt(
        self, search_id: int, attempt_number: int, attempt: PlannedAttempt
    ) -> None:
        earlier_attempts = self._planned_attempts[search_id][: attempt_number - 1]
        self._planned_attempts[search_id] = (*earlier_attempts, attempt)

    async def record_failed_sources(
        self, search_id: int, attempt_number: int, sources: Sequence[str]
    ) -> None:
        self._failed_sources[search_id][attempt_number] = tuple(sources)

    async def record_shortlist(self, search_id: int, job_ids: Sequence[int]) -> None:
        search = self._searches[search_id]
        self._searches[search_id] = replace(search, shortlist_job_ids=tuple(job_ids))

    async def save_match(
        self, search_id: int, job_id: int, match: Match | None, shortlist_rank: int
    ) -> None:
        ranked_match = _RankedMatch(job_id=job_id, match=match, rank=shortlist_rank)
        self._ranked_matches[search_id][job_id] = ranked_match

    async def matches(self, search_id: int) -> tuple[SearchMatch, ...]:
        ranked_matches = self._ranked_matches.get(search_id, {}).values()
        best_first = sorted(ranked_matches, key=_RankedMatch.order_key)
        return tuple(SearchMatch(job_id=ranked.job_id, match=ranked.match) for ranked in best_first)

    async def rank_matches(self, search_id: int) -> None:
        ranked_matches = self._ranked_matches[search_id]
        best_first = sorted(ranked_matches.values(), key=_RankedMatch.order_key)
        for position, ranked in enumerate(best_first, start=1):
            ranked_matches[ranked.job_id] = replace(ranked, rank=position)

    async def mark_running(self, search_id: int) -> None:
        await self._refuse_while_another_runs()
        self._set_status(search_id, SearchStatus.RUNNING, interruption_reason=None)

    async def mark_completed(self, search_id: int, finished_at: datetime) -> None:
        self._set_status(search_id, SearchStatus.COMPLETED, interruption_reason=None)
        self._searches[search_id] = replace(self._searches[search_id], finished_at=finished_at)

    async def mark_interrupted(self, search_id: int, reason: InterruptionReason) -> None:
        self._set_status(search_id, SearchStatus.INTERRUPTED, interruption_reason=reason)

    def _set_status(
        self,
        search_id: int,
        status: SearchStatus,
        interruption_reason: InterruptionReason | None,
    ) -> None:
        search = self._searches[search_id]
        self._searches[search_id] = replace(
            search, status=status, interruption_reason=interruption_reason
        )

    async def previous_completed_finished_at(self, search_id: int) -> datetime | None:
        started_at = self._searches[search_id].started_at
        earlier_finishes = [
            search.finished_at
            for search in self._searches.values()
            if search.finished_at is not None and search.finished_at < started_at
        ]
        return max(earlier_finishes, default=None)

    @asynccontextmanager
    async def hold_run_lock(self, search_id: int) -> AsyncGenerator[None]:
        if search_id in self._locked_search_ids:
            message = f"Search {search_id} is being advanced by another runner"
            raise SearchLocked(message)
        self._locked_search_ids.add(search_id)
        try:
            yield
        finally:
            self._locked_search_ids.discard(search_id)


@dataclass(frozen=True)
class _RankedMatch:
    job_id: int
    match: Match | None
    rank: int

    @property
    def score(self) -> int | None:
        if self.match is None:
            return None
        return self.match.score

    def order_key(self) -> tuple[bool, int, int, int]:
        """The order of matches: scored first, by score descending, then by rank, then by Job ID."""
        is_unscored = self.score is None
        descending_score = 0 if self.score is None else -self.score
        return (is_unscored, descending_score, self.rank, self.job_id)
