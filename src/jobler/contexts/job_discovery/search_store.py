"""The Search Store Protocol: where Searches are kept with their attempts and Matches.

A Search's progress is written here as it happens: each attempt's Query Plan as it starts, its
failed Sources as it fetches, the Shortlist as it ranks, and each Match as it is judged. Reading a
Search, running or not, therefore needs nothing else.
"""

from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from jobler.contexts.job_discovery.filters import Filters
from jobler.contexts.job_discovery.query_plan import QueryPlan
from jobler.contexts.job_discovery.source_adapter import SourceQuery
from jobler.contexts.matching.match import Match


class SearchStatus(StrEnum):
    """running → completed, or running → interrupted → (resume) running. Completed is final."""

    RUNNING = "running"
    COMPLETED = "completed"
    INTERRUPTED = "interrupted"


class InterruptionReason(StrEnum):
    """Why a Search stopped before finishing; none of them carries the Candidate's text."""

    MODEL_UNREACHABLE = "model_unreachable"
    STORE_UNREACHABLE = "store_unreachable"
    UNEXPECTED = "unexpected"
    RESTARTED = "restarted"
    SHUTDOWN = "shutdown"


class PlannedAttempt(BaseModel):
    """A Search attempt as planned: its Query Plan, its queries, and whether the plan fell back."""

    model_config = ConfigDict(frozen=True)

    query_plan: QueryPlan
    queries: tuple[SourceQuery, ...]
    used_fallback_plan: bool


class SearchAttempt(PlannedAttempt):
    """A Search attempt as recorded: its plan, and the Sources that failed when it fetched."""

    failed_sources: tuple[str, ...] = ()

    @classmethod
    def recorded(cls, planned: PlannedAttempt, failed_sources: Sequence[str]) -> SearchAttempt:
        """The planned attempt with the Sources that failed when it fetched."""
        return cls(
            query_plan=planned.query_plan,
            queries=planned.queries,
            used_fallback_plan=planned.used_fallback_plan,
            failed_sources=tuple(failed_sources),
        )


@dataclass(frozen=True)
class StoredSearch:
    """A Search as the store keeps it."""

    id: int
    status: SearchStatus
    interruption_reason: InterruptionReason | None
    filters: Filters
    attempts: tuple[SearchAttempt, ...]
    shortlist_job_ids: tuple[int, ...]  # The latest attempt's Shortlist, best first.
    remote_excluded_by_profile: bool
    started_at: datetime
    finished_at: datetime | None

    def __post_init__(self) -> None:
        is_interrupted = self.status is SearchStatus.INTERRUPTED
        has_interruption_reason = self.interruption_reason is not None
        if is_interrupted != has_interruption_reason:
            message = "a Search has an interruption reason exactly when it is interrupted"
            raise ValueError(message)


class SearchMatch(BaseModel):
    """A judged Job in a Search; the Match is None when the Judge's answer never fit."""

    model_config = ConfigDict(frozen=True)

    job_id: int
    match: Match | None


@dataclass(frozen=True)
class SearchSummary:
    """A Search and how many of its Matches are Strong Matches."""

    search: StoredSearch
    strong_match_count: int


class SearchAlreadyRunning(Exception):
    """Another Search is running, and only one runs at a time."""

    def __init__(self, running_search_id: int | None) -> None:
        """running_search_id is None when the running Search finished before it could be read."""
        super().__init__(f"Search {running_search_id} is running")
        self.running_search_id = running_search_id


class SearchLocked(Exception):
    """Another runner is advancing this Search."""


class SearchStore(Protocol):
    """Keeps Searches, their attempts and their Matches."""

    def create_holding_run_lock(
        self, filters: Filters, *, remote_excluded_by_profile: bool, started_at: datetime
    ) -> AbstractAsyncContextManager[int]:
        """Create a running Search and hold its run lock until the context exits; yields its ID.

        The Search is never seen running with its lock free, so no orphan sweep mistakes a Search
        being started for one a stopped runner left behind. Raises SearchAlreadyRunning while
        another Search runs.
        """
        ...

    async def get(self, search_id: int) -> StoredSearch | None: ...

    async def list_searches(self, strong_match_score: int) -> tuple[SearchSummary, ...]:
        """Every Search, newest first, with its count of Matches scoring strong_match_score+."""
        ...

    async def running_search_id(self) -> int | None: ...

    async def record_attempt(
        self, search_id: int, attempt_number: int, attempt: PlannedAttempt
    ) -> None:
        """Keep the planned attempt at its 1-based number, replacing any recorded from there on."""
        ...

    async def record_failed_sources(
        self, search_id: int, attempt_number: int, sources: Sequence[str]
    ) -> None:
        """Keep the Sources that failed when the attempt at its 1-based number fetched."""
        ...

    async def record_shortlist(self, search_id: int, job_ids: Sequence[int]) -> None: ...

    async def save_match(
        self, search_id: int, job_id: int, match: Match | None, shortlist_rank: int
    ) -> None:
        """Keep the Job's Match in the Search, replacing any earlier one for the same Job."""
        ...

    async def matches(self, search_id: int) -> tuple[SearchMatch, ...]:
        """By score, best first and unscored last, then by rank, then by Job ID."""
        ...

    async def rank_matches(self, search_id: int) -> None:
        """Rewrite each Match's rank as its position in the order of matches."""
        ...

    async def mark_running(self, search_id: int) -> None:
        """Mark an interrupted Search running; raises SearchAlreadyRunning while another runs."""
        ...

    async def mark_completed(self, search_id: int, finished_at: datetime) -> None: ...

    async def mark_interrupted(self, search_id: int, reason: InterruptionReason) -> None: ...

    async def previous_completed_finished_at(self, search_id: int) -> datetime | None:
        """When the latest Search completed before this one began, if one did."""
        ...

    def hold_run_lock(self, search_id: int) -> AbstractAsyncContextManager[None]:
        """Hold the right to advance the Search; raises SearchLocked when another holder has it."""
        ...
