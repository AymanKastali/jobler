"""What the handlers are given, typed as Protocols; the app's lifespan builds the real objects."""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Request

from jobler.contexts.job_discovery.job_store import JobStore
from jobler.contexts.job_discovery.source_adapter import SourceAdapter
from jobler.workflows.search import Clock


def get_source_adapters(request: Request) -> Sequence[SourceAdapter]:
    """The adapter of every Source a Search fetches, built once by the app's lifespan."""
    return request.app.state.source_adapters


def get_job_store(request: Request) -> JobStore:
    """The store that keeps Jobs between Searches, built once by the app's lifespan."""
    return request.app.state.job_store


def get_clock() -> Clock:
    """The real clock: the current time in UTC."""
    return _utc_now


def _utc_now() -> datetime:
    return datetime.now(UTC)


SourceAdaptersDependency = Annotated[Sequence[SourceAdapter], Depends(get_source_adapters)]
JobStoreDependency = Annotated[JobStore, Depends(get_job_store)]
ClockDependency = Annotated[Clock, Depends(get_clock)]
