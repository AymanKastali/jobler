"""A Search's result as the Candidate reads it: ranked Jobs, their Matches, and what is new.

Everything here is computed when the result is read, never stored, so it stays true when Jobs or
earlier Searches are deleted later.
"""

from dataclasses import dataclass
from datetime import datetime

from jobler.contexts.job_discovery.filters import salary_unverified
from jobler.contexts.job_discovery.job_store import JobStore, StoredJob
from jobler.contexts.job_discovery.search_store import (
    SearchMatch,
    SearchStatus,
    SearchStore,
    StoredSearch,
)
from jobler.contexts.matching.match import Match


@dataclass(frozen=True)
class ResultJob:
    """A ranked Job, its Match if judged, whether it is new, and if its salary went unchecked."""

    stored_job: StoredJob
    match: Match | None
    is_new: bool
    salary_unverified: bool


@dataclass(frozen=True)
class SearchResult:
    """A Search and its ranked Jobs."""

    search: StoredSearch
    ranked_jobs: tuple[ResultJob, ...]


async def read_search_result(
    search_id: int, search_store: SearchStore, job_store: JobStore
) -> SearchResult | None:
    """The Search's result, or None when there is no such Search.

    Judged Jobs come first, best first, without Matches below the minimum Match Score; a Match
    with no score stays, since a missing score is not a low one. While the Search is unfinished,
    its Shortlisted Jobs not yet judged follow in Shortlist order. A Job deleted since is skipped.
    """
    search = await search_store.get(search_id)
    if search is None:
        return None
    search_matches = await search_store.matches(search_id)
    min_match_score = search.filters.min_match_score
    shown_matches = [
        search_match
        for search_match in search_matches
        if _passes_min_match_score(search_match, min_match_score)
    ]
    match_by_job_id = {search_match.job_id: search_match.match for search_match in shown_matches}
    ranked_job_ids = [*match_by_job_id, *_unjudged_shortlist(search, search_matches)]
    stored_jobs = await job_store.find_jobs(ranked_job_ids)
    new_since = await search_store.previous_completed_finished_at(search_id)
    min_salary = search.filters.min_salary
    ranked_jobs = tuple(
        ResultJob(
            stored_job=stored,
            match=match_by_job_id.get(stored.id),
            is_new=_is_new(stored, new_since),
            salary_unverified=salary_unverified(stored.job, min_salary),
        )
        for stored in stored_jobs
    )
    return SearchResult(search=search, ranked_jobs=ranked_jobs)


def _passes_min_match_score(search_match: SearchMatch, min_match_score: int | None) -> bool:
    match = search_match.match
    if min_match_score is None or match is None:
        return True
    return match.score >= min_match_score


def _unjudged_shortlist(search: StoredSearch, search_matches: tuple[SearchMatch, ...]) -> list[int]:
    """The Shortlisted Job IDs the Judge has not reached yet; none once the Search completed."""
    if search.status is SearchStatus.COMPLETED:
        return []
    judged_job_ids = {search_match.job_id for search_match in search_matches}
    return [job_id for job_id in search.shortlist_job_ids if job_id not in judged_job_ids]


def _is_new(stored_job: StoredJob, new_since: datetime | None) -> bool:
    """New when first seen after the previous Search completed; all are new at first."""
    if new_since is None:
        return True
    return stored_job.first_seen_at > new_since
