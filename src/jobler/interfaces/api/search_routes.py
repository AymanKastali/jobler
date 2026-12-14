"""The Search endpoints: start and resume Searches in the background, read them, follow them.

A Search never runs inside a request: starting one returns at once, and the event stream only
observes, so closing it cancels nothing.
"""

from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, Response, status
from fastapi.sse import EventSourceResponse, ServerSentEvent

from jobler.contexts.job_discovery.search_store import SearchAlreadyRunning, SearchLocked
from jobler.interfaces.api.dependencies import (
    SEARCH_NOT_FOUND_DETAIL,
    ExistingSearchIdDependency,
    JobStoreDependency,
    SearchEventBrokerDependency,
    SearchRunnerDependency,
    SearchStoreDependency,
    StrongMatchScoreDependency,
)
from jobler.interfaces.api.error_responses import ErrorResponses, http_error_for
from jobler.interfaces.api.schemas import (
    SearchResultResponse,
    SearchStartedResponse,
    SearchSummaryResponse,
    StartSearchRequest,
)
from jobler.interfaces.api.search_event_payloads import server_sent_event
from jobler.workflows.search_events import search_progress
from jobler.workflows.search_results import read_search_result
from jobler.workflows.search_runner import (
    NoProfileSaved,
    SearchAlreadyCompleted,
    SearchNotFound,
    SearchNotResumable,
    UnknownSources,
)

_SEARCH_RUNNING_DETAIL = "A Search is running; only one runs at a time."
_UNKNOWN_SOURCES_DETAIL = "The Source Filter names a Source Jobler does not search."

_START_ERROR_RESPONSES: ErrorResponses = {
    NoProfileSaved: (
        status.HTTP_409_CONFLICT,
        "Save a Profile before searching: Searches rank Jobs against it.",
    ),
}
_RESUME_ERROR_RESPONSES: ErrorResponses = {
    SearchNotFound: (status.HTTP_404_NOT_FOUND, SEARCH_NOT_FOUND_DETAIL),
    SearchAlreadyCompleted: (
        status.HTTP_409_CONFLICT,
        "This Search has completed; start a new Search instead.",
    ),
    SearchLocked: (status.HTTP_409_CONFLICT, "This Search is already being resumed."),
    SearchNotResumable: (
        status.HTTP_409_CONFLICT,
        "This Search stopped before its first checkpoint; start a new Search instead.",
    ),
}

search_router = APIRouter(prefix="/searches")


@search_router.post("", status_code=status.HTTP_202_ACCEPTED)
async def start_search(
    start_request: StartSearchRequest, runner: SearchRunnerDependency, response: Response
) -> SearchStartedResponse:
    """Start a Search with the Filters; it runs in the background, followed through its events."""
    try:
        search_id = await runner.start(start_request.filters)
    except SearchAlreadyRunning as error:
        raise _search_running_conflict(error) from error
    except NoProfileSaved as error:
        raise http_error_for(error, _START_ERROR_RESPONSES) from error
    except UnknownSources as error:
        raise _unknown_sources_error(error) from error
    response.headers["Location"] = f"/searches/{search_id}"
    return SearchStartedResponse(search_id=search_id)


@search_router.get("")
async def list_searches(
    search_store: SearchStoreDependency, strong_match_score: StrongMatchScoreDependency
) -> list[SearchSummaryResponse]:
    """Every Search, newest first, with how many Strong Matches it found."""
    summaries = await search_store.list_searches(strong_match_score)
    return [SearchSummaryResponse.from_summary(summary) for summary in summaries]


@search_router.get("/{search_id}")
async def get_search(
    search_id: int, search_store: SearchStoreDependency, job_store: JobStoreDependency
) -> SearchResultResponse:
    """The Search with its Filters, attempts and ranked Jobs, running or not."""
    result = await read_search_result(search_id, search_store, job_store)
    if result is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, SEARCH_NOT_FOUND_DETAIL)
    return SearchResultResponse.from_result(result)


@search_router.get("/{search_id}/events", response_class=EventSourceResponse)
async def follow_search(
    search_id: ExistingSearchIdDependency,
    search_store: SearchStoreDependency,
    job_store: JobStoreDependency,
    broker: SearchEventBrokerDependency,
) -> AsyncIterator[ServerSentEvent]:
    """The Search's snapshot, then its progress, until it completes or is interrupted."""
    async for event in search_progress(search_id, search_store, job_store, broker):
        yield server_sent_event(event)


@search_router.post("/{search_id}/resume", status_code=status.HTTP_202_ACCEPTED)
async def resume_search(search_id: int, runner: SearchRunnerDependency) -> SearchStartedResponse:
    """Continue an interrupted Search from its last checkpoint, in the background."""
    try:
        await runner.resume(search_id)
    except SearchAlreadyRunning as error:
        raise _search_running_conflict(error) from error
    except (SearchNotFound, SearchAlreadyCompleted, SearchLocked, SearchNotResumable) as error:
        raise http_error_for(error, _RESUME_ERROR_RESPONSES) from error
    return SearchStartedResponse(search_id=search_id)


def _search_running_conflict(error: SearchAlreadyRunning) -> HTTPException:
    detail = {"message": _SEARCH_RUNNING_DETAIL, "running_search_id": error.running_search_id}
    return HTTPException(status.HTTP_409_CONFLICT, detail)


def _unknown_sources_error(error: UnknownSources) -> HTTPException:
    # The detail names the Sources Jobler knows, never the names the request sent.
    detail = {"message": _UNKNOWN_SOURCES_DETAIL, "known_sources": list(error.known_sources)}
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail)
