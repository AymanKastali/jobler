"""The JSON the API reads and writes."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, StringConstraints

from jobler.contexts.job_discovery.job import Attribution
from jobler.contexts.job_discovery.job_store import StoredJob
from jobler.contexts.matching.match import Match
from jobler.workflows.ranking import RankedJob

MAX_KEYWORDS_LENGTH = 200


class SearchRequest(BaseModel):
    """The keywords a Search fetches every Source for, trimmed of surrounding spaces."""

    keywords: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_KEYWORDS_LENGTH)
    ]


class AttributionResponse(BaseModel):
    """The visible "via [Source]" link a Source's Terms require beside its Job."""

    source: str
    url: str

    @classmethod
    def from_attribution(cls, attribution: Attribution) -> AttributionResponse:
        return cls(source=attribution.source, url=attribution.url)


class JobResponse(BaseModel):
    """One Job, with its storage ID, the dates it was first and last seen, and its Attributions."""

    id: int
    title: str
    company: str
    location: str
    description: str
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
        return cls(
            id=stored_job.id,
            title=job.title,
            company=job.company,
            location=job.location,
            description=job.description,
            posted_at=job.posted_at,
            first_seen_at=stored_job.first_seen_at,
            last_seen_at=stored_job.last_seen_at,
            attributions=attributions,
        )


class RankedJobResponse(BaseModel):
    """One Shortlisted Job and its Match; the Match is null when the Judge's answer never fit."""

    job: JobResponse
    match: Match | None

    @classmethod
    def from_ranked_job(cls, ranked_job: RankedJob) -> RankedJobResponse:
        return cls(job=JobResponse.from_stored_job(ranked_job.stored_job), match=ranked_job.match)


class SearchResponse(BaseModel):
    """The ranked Shortlist and the Sources the Search could not reach, shown as a notice."""

    ranked_jobs: list[RankedJobResponse]
    failed_sources: list[str]


class JobListResponse(BaseModel):
    """Every Job the store holds that has not expired."""

    jobs: list[JobResponse]
