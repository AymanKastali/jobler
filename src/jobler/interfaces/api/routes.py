"""The endpoints: each parses the request, calls the core and shapes the result."""

from collections.abc import Sequence

from fastapi import APIRouter, status

from jobler.contexts.job_discovery.job_store import StoredJob
from jobler.infrastructure.embedder import EmbedderUnavailable
from jobler.infrastructure.structured_llm import LlmUnavailable
from jobler.interfaces.api.dependencies import (
    ClockDependency,
    JobStoreDependency,
    ProfileStoreDependency,
    RankingServicesDependency,
    SourceAdaptersDependency,
)
from jobler.interfaces.api.error_responses import (
    LLM_UNAVAILABLE_DETAIL,
    ErrorResponses,
    http_error_for,
)
from jobler.interfaces.api.schemas import (
    JobListResponse,
    JobResponse,
    RankedJobResponse,
    SearchRequest,
    SearchResponse,
)
from jobler.workflows.ranking import NoProfileSaved, search_and_rank

_SEARCH_ERROR_RESPONSES: ErrorResponses = {
    NoProfileSaved: (
        status.HTTP_409_CONFLICT,
        "Save a Profile before searching: ranking matches Jobs against it.",
    ),
    EmbedderUnavailable: (
        status.HTTP_503_SERVICE_UNAVAILABLE,
        (
            "The embedding model is unreachable. "
            "Check that Ollama is running and the embedding model is pulled."
        ),
    ),
    LlmUnavailable: (status.HTTP_503_SERVICE_UNAVAILABLE, LLM_UNAVAILABLE_DETAIL),
}
_HANDLED_SEARCH_ERRORS = tuple(_SEARCH_ERROR_RESPONSES)

router = APIRouter()


@router.post("/searches")
async def search_sources(  # noqa: PLR0913, PLR0917 - FastAPI injects one dependency per parameter
    search_request: SearchRequest,
    source_adapters: SourceAdaptersDependency,
    job_store: JobStoreDependency,
    profile_store: ProfileStoreDependency,
    ranking_services: RankingServicesDependency,
    clock: ClockDependency,
) -> SearchResponse:
    """Run a Search for the keywords, then rank every live Job against the saved Profile.

    Sources that could not be reached are named, not fatal. A Search needs a saved Profile and
    reachable models, and says so when either is missing.
    """
    try:
        ranked_search = await search_and_rank(
            search_request.keywords,
            profile_store,
            source_adapters,
            job_store,
            ranking_services,
            clock,
        )
    except _HANDLED_SEARCH_ERRORS as error:
        raise http_error_for(error, _SEARCH_ERROR_RESPONSES) from error
    ranked_jobs = [
        RankedJobResponse.from_ranked_job(ranked) for ranked in ranked_search.ranked_jobs
    ]
    return SearchResponse(
        ranked_jobs=ranked_jobs, failed_sources=list(ranked_search.failed_sources)
    )


@router.get("/jobs")
async def list_jobs(job_store: JobStoreDependency, clock: ClockDependency) -> JobListResponse:
    """Every Job still open, most recently posted first."""
    stored_jobs = await job_store.list_jobs(clock())
    return JobListResponse(jobs=_job_responses(stored_jobs))


def _job_responses(stored_jobs: Sequence[StoredJob]) -> list[JobResponse]:
    return [JobResponse.from_stored_job(stored_job) for stored_job in stored_jobs]
