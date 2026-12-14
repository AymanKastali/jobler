"""The JSON the API reads and writes."""

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from jobler.contexts.job_discovery.filters import Filters
from jobler.contexts.job_discovery.job import Attribution
from jobler.contexts.job_discovery.job_store import StoredJob
from jobler.contexts.job_discovery.listing import Salary, Workplace
from jobler.contexts.job_discovery.search_store import (
    InterruptionReason,
    SearchAttempt,
    SearchStatus,
    SearchSummary,
)
from jobler.contexts.matching.match import Match
from jobler.workflows.search_results import ResultJob, SearchResult


class StartSearchRequest(BaseModel):
    """The Filters a new Search honours; every Filter, and the Filters themselves, optional."""

    model_config = ConfigDict(extra="forbid")

    filters: Filters = Filters()


class SearchStartedResponse(BaseModel):
    """The ID of the Search that now runs in the background."""

    search_id: int


class AttributionResponse(BaseModel):
    """The visible "via [Source]" link a Source's Terms require beside its Job."""

    source: str
    url: str

    @classmethod
    def from_attribution(cls, attribution: Attribution) -> AttributionResponse:
        return cls(source=attribution.source, url=attribution.url)


class SalaryResponse(BaseModel):
    """The salary a Job states; amounts are exact decimals, written as strings."""

    minimum: Decimal | None
    maximum: Decimal | None
    currency: str
    is_yearly: bool

    @classmethod
    def from_salary(cls, salary: Salary) -> SalaryResponse:
        return cls(
            minimum=salary.minimum,
            maximum=salary.maximum,
            currency=salary.currency,
            is_yearly=salary.is_yearly,
        )


class JobResponse(BaseModel):
    """One Job, with its storage ID, the dates it was first and last seen, and its Attributions."""

    id: int
    title: str
    company: str
    location: str
    description: str
    countries: list[str]
    workplace: Workplace
    salary: SalaryResponse | None
    posted_at: datetime
    first_seen_at: datetime
    last_seen_at: datetime
    attributions: list[AttributionResponse]

    @classmethod
    def from_stored_job(cls, stored_job: StoredJob) -> JobResponse:
        job = stored_job.job
        attributions = [
            AttributionResponse.from_attribution(attribution) for attribution in job.attributions
        ]
        salary = SalaryResponse.from_salary(job.salary) if job.salary else None
        return cls(
            id=stored_job.id,
            title=job.title,
            company=job.company,
            location=job.location,
            description=job.description,
            countries=list(job.countries),
            workplace=job.workplace,
            salary=salary,
            posted_at=job.posted_at,
            first_seen_at=stored_job.first_seen_at,
            last_seen_at=stored_job.last_seen_at,
            attributions=attributions,
        )


class JobListResponse(BaseModel):
    """Every Job the store holds that has not expired."""

    jobs: list[JobResponse]


class SearchSummaryResponse(BaseModel):
    """One Search in the list of Searches, with its count of Strong Matches."""

    id: int
    status: SearchStatus
    interruption_reason: InterruptionReason | None
    filters: Filters
    started_at: datetime
    finished_at: datetime | None
    strong_match_count: int

    @classmethod
    def from_summary(cls, summary: SearchSummary) -> SearchSummaryResponse:
        search = summary.search
        return cls(
            id=search.id,
            status=search.status,
            interruption_reason=search.interruption_reason,
            filters=search.filters,
            started_at=search.started_at,
            finished_at=search.finished_at,
            strong_match_count=summary.strong_match_count,
        )


class ResultJobResponse(BaseModel):
    """A ranked Job: its Match (null until judged, or when the answer never fit), and labels."""

    job: JobResponse
    match: Match | None
    is_new: bool
    salary_unverified: bool

    @classmethod
    def from_result_job(cls, result_job: ResultJob) -> ResultJobResponse:
        return cls(
            job=JobResponse.from_stored_job(result_job.stored_job),
            match=result_job.match,
            is_new=result_job.is_new,
            salary_unverified=result_job.salary_unverified,
        )


class SearchResultResponse(BaseModel):
    """A Search, its attempts and its ranked Jobs.

    remote_excluded_by_profile explains an empty result: the Profile wants no remote work, and
    every Source so far lists remote Jobs only.
    """

    id: int
    status: SearchStatus
    interruption_reason: InterruptionReason | None
    filters: Filters
    attempts: list[SearchAttempt]
    ranked_jobs: list[ResultJobResponse]
    remote_excluded_by_profile: bool
    started_at: datetime
    finished_at: datetime | None

    @classmethod
    def from_result(cls, result: SearchResult) -> SearchResultResponse:
        search = result.search
        ranked_jobs = [ResultJobResponse.from_result_job(ranked) for ranked in result.ranked_jobs]
        return cls(
            id=search.id,
            status=search.status,
            interruption_reason=search.interruption_reason,
            filters=search.filters,
            attempts=list(search.attempts),
            ranked_jobs=ranked_jobs,
            remote_excluded_by_profile=search.remote_excluded_by_profile,
            started_at=search.started_at,
            finished_at=search.finished_at,
        )
