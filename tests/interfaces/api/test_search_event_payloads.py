"""Each Search progress event becomes a named Server-Sent Event with a JSON payload."""

from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from fastapi.encoders import jsonable_encoder
from ranking_fakes import match_scoring

from jobler.contexts.job_discovery.filters import Filters
from jobler.contexts.job_discovery.job import Job
from jobler.contexts.job_discovery.job_store import StoredJob
from jobler.contexts.job_discovery.listing import Listing
from jobler.contexts.job_discovery.query_plan import QueryPlan
from jobler.contexts.job_discovery.search_store import (
    InterruptionReason,
    SearchStatus,
    StoredSearch,
)
from jobler.contexts.job_discovery.source_adapter import SourceQuery
from jobler.interfaces.api.search_event_payloads import server_sent_event
from jobler.workflows.search_events import (
    AttemptStarted,
    Broadening,
    JobJudged,
    JobsRanked,
    SearchCompleted,
    SearchEvent,
    SearchInterrupted,
    SearchSnapshot,
    SourceFailed,
    SourceFetched,
)
from jobler.workflows.search_results import SearchResult

type MakeListing = Callable[..., Listing]

NOW = datetime(2026, 12, 14, 10, tzinfo=UTC)
SEARCH = StoredSearch(
    id=1,
    status=SearchStatus.COMPLETED,
    interruption_reason=None,
    filters=Filters(),
    attempts=(),
    shortlist_job_ids=(),
    remote_excluded_by_profile=False,
    started_at=NOW,
    finished_at=NOW,
)
RESULT = SearchResult(search=SEARCH, ranked_jobs=())


def payload_of(event: SearchEvent) -> tuple[str, object]:
    """The event's name, and its data as the JSON a client reads."""
    sent = server_sent_event(event)
    return sent.event or "", jsonable_encoder(sent.data)


def test_flat_events_carry_their_fields() -> None:
    assert payload_of(SourceFetched(source="himalayas", attempt=1, listing_count=4)) == (
        "source_fetched",
        {"source": "himalayas", "attempt": 1, "listing_count": 4},
    )
    assert payload_of(SourceFailed(source="broken", attempt=2)) == (
        "source_failed",
        {"source": "broken", "attempt": 2},
    )
    assert payload_of(Broadening(attempt=1, strong_match_count=3, enough_strong_matches=10)) == (
        "broadening",
        {"attempt": 1, "strong_match_count": 3, "enough_strong_matches": 10},
    )
    assert payload_of(SearchInterrupted(InterruptionReason.SHUTDOWN)) == (
        "search_interrupted",
        {"reason": "shutdown"},
    )


def test_attempt_started_lists_its_plan_and_queries() -> None:
    plan = QueryPlan(titles=("Backend Engineer",), keywords=("Python",))
    event = AttemptStarted(
        attempt=1,
        query_plan=plan,
        queries=(SourceQuery(("Backend Engineer",)), SourceQuery(("Backend Engineer", "Python"))),
        used_fallback_plan=False,
    )

    name, payload = payload_of(event)

    assert name == "attempt_started"
    assert payload == {
        "attempt": 1,
        "query_plan": {"titles": ["Backend Engineer"], "keywords": ["Python"]},
        "queries": [["Backend Engineer"], ["Backend Engineer", "Python"]],
        "used_fallback_plan": False,
    }


def test_jobs_ranked_carries_each_job_without_a_match(make_listing: MakeListing) -> None:
    stored = StoredJob(id=5, job=Job((make_listing(),)), first_seen_at=NOW, last_seen_at=NOW)

    name, payload = payload_of(JobsRanked(attempt=1, shortlist=(stored,)))

    assert name == "jobs_ranked"
    assert isinstance(payload, dict)
    assert [job["id"] for job in payload["shortlist"]] == [5]


@pytest.mark.parametrize("match", [match_scoring(70), None])
def test_job_judged_carries_the_match_or_null(match: object) -> None:
    name, payload = payload_of(JobJudged(job_id=5, match=match))  # type: ignore[arg-type]

    assert name == "job_judged"
    assert isinstance(payload, dict)
    assert payload["job_id"] == 5
    assert (payload["match"] is None) == (match is None)


@pytest.mark.parametrize(
    ("event", "name"),
    [(SearchSnapshot(RESULT), "snapshot"), (SearchCompleted(RESULT), "search_completed")],
)
def test_snapshot_and_completion_carry_the_search_result(event: SearchEvent, name: str) -> None:
    sent_name, payload = payload_of(event)

    assert sent_name == name
    assert isinstance(payload, dict)
    assert payload["id"] == 1
    assert payload["status"] == "completed"
