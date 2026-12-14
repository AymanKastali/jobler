"""The endpoints: each parses the request, calls the core and shapes the result."""

from collections.abc import Sequence

from fastapi import APIRouter

from jobler.contexts.job_discovery.job_store import StoredJob
from jobler.interfaces.api.dependencies import (
    ClockDependency,
    JobStoreDependency,
    SourceAdaptersDependency,
)
from jobler.interfaces.api.schemas import (
    JobListResponse,
    JobResponse,
    SearchRequest,
    SearchResponse,
)
from jobler.workflows.search import UNSEEN_JOB_RETENTION, run_search

router = APIRouter()


@router.post("/searches")
async def search_sources(
    search_request: SearchRequest,
    source_adapters: SourceAdaptersDependency,
    job_store: JobStoreDependency,
    clock: ClockDependency,
) -> SearchResponse:
    """Run a Search for the keywords; Sources that could not be reached are named, not fatal."""
    search_result = await run_search(
        search_request.keywords,
        source_adapters,
        job_store,
        clock,
        retention=UNSEEN_JOB_RETENTION,
    )
    jobs = _job_responses(search_result.jobs)
    return SearchResponse(jobs=jobs, failed_sources=list(search_result.failed_sources))


def _job_responses(stored_jobs: Sequence[StoredJob]) -> list[JobResponse]:
    return [JobResponse.from_stored_job(stored_job) for stored_job in stored_jobs]


@router.get("/jobs")
async def list_jobs(job_store: JobStoreDependency, clock: ClockDependency) -> JobListResponse:
    """Every Job still open, most recently posted first."""
    stored_jobs = await job_store.list_jobs(clock())
    return JobListResponse(jobs=_job_responses(stored_jobs))
