"""What the handlers are given, typed as Protocols; the app's lifespan builds the real objects."""

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from jobler.contexts.candidate.cv_converter import CvConverter
from jobler.contexts.candidate.original_cv_store import OriginalCvStore
from jobler.contexts.candidate.profile_extractor import ProfileExtractor
from jobler.contexts.candidate.profile_store import ProfileStore
from jobler.contexts.job_discovery.job_store import JobStore
from jobler.contexts.job_discovery.search_store import SearchStore
from jobler.workflows.clock import Clock, utc_now
from jobler.workflows.search_events import SearchEventBroker
from jobler.workflows.search_runner import SearchRunner

SEARCH_NOT_FOUND_DETAIL = "There is no Search with this ID."


def get_job_store(request: Request) -> JobStore:
    """The store that keeps Jobs between Searches, built once by the app's lifespan."""
    return request.app.state.job_store


def get_cv_converter(request: Request) -> CvConverter:
    """The converter that reads a CV's text, built once by the app's lifespan."""
    return request.app.state.cv_converter


def get_original_cv_store(request: Request) -> OriginalCvStore:
    """The store that keeps the Original CV, built once by the app's lifespan."""
    return request.app.state.original_cv_store


def get_profile_extractor(request: Request) -> ProfileExtractor:
    """The extractor that reads a Profile Draft from a CV, built once by the app's lifespan."""
    return request.app.state.profile_extractor


def get_profile_store(request: Request) -> ProfileStore:
    """The store that keeps the saved Profile, built once by the app's lifespan."""
    return request.app.state.profile_store


def get_search_runner(request: Request) -> SearchRunner:
    """The runner that starts and resumes Searches in the background, built by the lifespan."""
    return request.app.state.search_runner


def get_search_store(request: Request) -> SearchStore:
    """The store that keeps Searches and their Matches, built once by the app's lifespan."""
    return request.app.state.search_store


def get_search_event_broker(request: Request) -> SearchEventBroker:
    """The broker that fans out each Search's progress events, built once by the lifespan."""
    return request.app.state.search_event_broker


def get_strong_match_score(request: Request) -> int:
    """The Match Score from which a Match is strong, read from the settings by the lifespan."""
    return request.app.state.strong_match_score


def get_clock() -> Clock:
    """The real clock: the current time in UTC."""
    return utc_now


JobStoreDependency = Annotated[JobStore, Depends(get_job_store)]
ClockDependency = Annotated[Clock, Depends(get_clock)]
CvConverterDependency = Annotated[CvConverter, Depends(get_cv_converter)]
OriginalCvStoreDependency = Annotated[OriginalCvStore, Depends(get_original_cv_store)]
ProfileExtractorDependency = Annotated[ProfileExtractor, Depends(get_profile_extractor)]
ProfileStoreDependency = Annotated[ProfileStore, Depends(get_profile_store)]
SearchRunnerDependency = Annotated[SearchRunner, Depends(get_search_runner)]
SearchStoreDependency = Annotated[SearchStore, Depends(get_search_store)]
SearchEventBrokerDependency = Annotated[SearchEventBroker, Depends(get_search_event_broker)]
StrongMatchScoreDependency = Annotated[int, Depends(get_strong_match_score)]


async def get_existing_search_id(search_id: int, search_store: SearchStoreDependency) -> int:
    """The path's Search ID, or a 404 before any response starts when there is no such Search."""
    search = await search_store.get(search_id)
    if search is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, SEARCH_NOT_FOUND_DETAIL)
    return search_id


ExistingSearchIdDependency = Annotated[int, Depends(get_existing_search_id)]
