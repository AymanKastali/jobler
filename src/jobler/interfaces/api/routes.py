"""The Jobs endpoint: every Job the store holds that is still open."""

from fastapi import APIRouter

from jobler.interfaces.api.dependencies import ClockDependency, JobStoreDependency
from jobler.interfaces.api.schemas import JobListResponse, JobResponse

router = APIRouter()


@router.get("/jobs")
async def list_jobs(job_store: JobStoreDependency, clock: ClockDependency) -> JobListResponse:
    """Every Job still open, most recently posted first."""
    stored_jobs = await job_store.list_jobs(clock())
    jobs = [JobResponse.from_stored_job(stored_job) for stored_job in stored_jobs]
    return JobListResponse(jobs=jobs)
