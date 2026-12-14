"""What the handlers are given, typed as Protocols; the app's lifespan builds the real objects."""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Request

from jobler.contexts.candidate.cv_converter import CvConverter
from jobler.contexts.candidate.original_cv_store import OriginalCvStore
from jobler.contexts.candidate.profile_extractor import ProfileExtractor
from jobler.contexts.candidate.profile_store import ProfileStore
from jobler.contexts.job_discovery.job_store import JobStore
from jobler.contexts.job_discovery.source_adapter import SourceAdapter
from jobler.workflows.clock import Clock
from jobler.workflows.ranking import RankingServices


def get_source_adapters(request: Request) -> Sequence[SourceAdapter]:
    """The adapter of every Source a Search fetches, built once by the app's lifespan."""
    return request.app.state.source_adapters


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


def get_ranking_services(request: Request) -> RankingServices:
    """The embedder, reranker and Judge a Search ranks with, built once by the app's lifespan."""
    return request.app.state.ranking_services


def get_clock() -> Clock:
    """The real clock: the current time in UTC."""
    return _utc_now


def _utc_now() -> datetime:
    return datetime.now(UTC)


SourceAdaptersDependency = Annotated[Sequence[SourceAdapter], Depends(get_source_adapters)]
JobStoreDependency = Annotated[JobStore, Depends(get_job_store)]
ClockDependency = Annotated[Clock, Depends(get_clock)]
CvConverterDependency = Annotated[CvConverter, Depends(get_cv_converter)]
OriginalCvStoreDependency = Annotated[OriginalCvStore, Depends(get_original_cv_store)]
ProfileExtractorDependency = Annotated[ProfileExtractor, Depends(get_profile_extractor)]
ProfileStoreDependency = Annotated[ProfileStore, Depends(get_profile_store)]
RankingServicesDependency = Annotated[RankingServices, Depends(get_ranking_services)]
