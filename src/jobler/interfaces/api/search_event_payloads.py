"""Each Search progress event as a Server-Sent Event: its name and its JSON payload."""

from fastapi.sse import ServerSentEvent

from jobler.interfaces.api.schemas import JobResponse, SearchResultResponse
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


def server_sent_event(event: SearchEvent) -> ServerSentEvent:
    """The event under its stream name, with a payload holding no Profile or error text."""
    name, payload = _named_payload(event)
    return ServerSentEvent(event=name, data=payload)


def _named_payload(event: SearchEvent) -> tuple[str, object]:
    match event:
        case SearchSnapshot(result=result):
            named_payload = ("snapshot", SearchResultResponse.from_result(result))
        case AttemptStarted():
            attempt_payload = {
                "attempt": event.attempt,
                "query_plan": event.query_plan.model_dump(mode="json"),
                "queries": [list(query.terms) for query in event.queries],
                "used_fallback_plan": event.used_fallback_plan,
            }
            named_payload = ("attempt_started", attempt_payload)
        case SourceFetched():
            fetched_payload = {
                "source": event.source,
                "attempt": event.attempt,
                "listing_count": event.listing_count,
            }
            named_payload = ("source_fetched", fetched_payload)
        case SourceFailed():
            named_payload = ("source_failed", {"source": event.source, "attempt": event.attempt})
        case JobsRanked():
            shortlist = [JobResponse.from_stored_job(stored) for stored in event.shortlist]
            named_payload = ("jobs_ranked", {"attempt": event.attempt, "shortlist": shortlist})
        case JobJudged():
            named_payload = ("job_judged", {"job_id": event.job_id, "match": event.match})
        case Broadening():
            broadening_payload = {
                "attempt": event.attempt,
                "strong_match_count": event.strong_match_count,
                "enough_strong_matches": event.enough_strong_matches,
            }
            named_payload = ("broadening", broadening_payload)
        case SearchCompleted(result=result):
            named_payload = ("search_completed", SearchResultResponse.from_result(result))
        case SearchInterrupted():
            named_payload = ("search_interrupted", {"reason": event.reason})
    return named_payload
