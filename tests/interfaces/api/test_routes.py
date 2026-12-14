"""The API's Search and Jobs endpoints, run against fakes: no Postgres, no network."""

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jobler.contexts.job_discovery.in_memory_job_store import InMemoryJobStore
from jobler.contexts.job_discovery.job_store import JobStore, StoredJob
from jobler.contexts.job_discovery.listing import Listing
from jobler.contexts.job_discovery.source_adapter import (
    SourceAdapter,
    SourceFetchError,
    SourceTerms,
)
from jobler.interfaces.api.dependencies import get_clock, get_job_store, get_source_adapters
from jobler.interfaces.api.routes import router

type MakeListing = Callable[..., Listing]

NOW = datetime(2026, 12, 14, 10, tzinfo=UTC)
JOB_URL = "https://himalayas.app/companies/acme/jobs/backend-engineer"


@dataclass
class RecordingAdapter:
    """A Source that reports the same Listings for any keywords, and remembers the keywords."""

    source: str
    listings: tuple[Listing, ...] = ()
    keywords_received: list[str] = field(default_factory=list)

    @property
    def terms(self) -> SourceTerms:
        return SourceTerms(source=self.source, max_requests_per_minute=60)

    async def fetch_listings(self, keywords: str) -> tuple[Listing, ...]:
        self.keywords_received.append(keywords)
        return self.listings


@dataclass(frozen=True)
class FailingAdapter:
    """A Source that cannot be reached."""

    source: str

    @property
    def terms(self) -> SourceTerms:
        return SourceTerms(source=self.source, max_requests_per_minute=60)

    async def fetch_listings(self, keywords: str) -> tuple[Listing, ...]:  # noqa: ARG002
        raise SourceFetchError(self.source)


class UnreachableJobStore:
    """A store whose database is down."""

    async def save_listings(
        self,
        listings: Sequence[Listing],  # noqa: ARG002
        seen_at: datetime,  # noqa: ARG002
    ) -> tuple[StoredJob, ...]:
        raise OSError

    async def list_jobs(self, now: datetime) -> tuple[StoredJob, ...]:  # noqa: ARG002
        raise OSError

    async def delete_expired(self, now: datetime, unseen_for: timedelta) -> int:  # noqa: ARG002
        raise OSError


def app_with(source_adapters: Sequence[SourceAdapter], job_store: JobStore) -> FastAPI:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_source_adapters] = lambda: source_adapters
    app.dependency_overrides[get_job_store] = lambda: job_store
    app.dependency_overrides[get_clock] = lambda: lambda: NOW
    return app


@pytest.fixture
def backend_engineer(make_listing: MakeListing) -> Listing:
    return make_listing(
        source_job_id="backend-engineer",
        location="Remote: Canada, United Kingdom",
        description="<p>Build APIs.</p>",
        url=JOB_URL,
    )


def test_a_search_returns_the_jobs_with_their_attributions(backend_engineer: Listing) -> None:
    adapter = RecordingAdapter("himalayas", (backend_engineer,))
    client = TestClient(app_with([adapter], InMemoryJobStore()))

    response = client.post("/searches", json={"keywords": "python developer"})

    assert response.status_code == 200
    assert response.json() == {
        "jobs": [
            {
                "id": 1,
                "title": "Backend Engineer",
                "company": "Acme",
                "location": "Remote: Canada, United Kingdom",
                "description": "<p>Build APIs.</p>",
                "posted_at": "2026-12-01T00:00:00Z",
                "first_seen_at": "2026-12-14T10:00:00Z",
                "last_seen_at": "2026-12-14T10:00:00Z",
                "attributions": [{"source": "himalayas", "url": JOB_URL}],
            }
        ],
        "failed_sources": [],
    }


def test_a_failed_source_is_named_in_failed_sources(backend_engineer: Listing) -> None:
    working = RecordingAdapter("himalayas", (backend_engineer,))
    client = TestClient(app_with([FailingAdapter("broken"), working], InMemoryJobStore()))

    response = client.post("/searches", json={"keywords": "python developer"})

    assert response.status_code == 200
    assert response.json()["failed_sources"] == ["broken"]
    assert len(response.json()["jobs"]) == 1


def test_keywords_are_trimmed_before_the_search() -> None:
    adapter = RecordingAdapter("himalayas")
    client = TestClient(app_with([adapter], InMemoryJobStore()))

    client.post("/searches", json={"keywords": "  python developer  "})

    assert adapter.keywords_received == ["python developer"]


@pytest.mark.parametrize("keywords", ["", "   ", "x" * 201])
def test_blank_or_too_long_keywords_are_refused(keywords: str) -> None:
    adapter = RecordingAdapter("himalayas")
    client = TestClient(app_with([adapter], InMemoryJobStore()))

    response = client.post("/searches", json={"keywords": keywords})

    assert response.status_code == 422
    assert adapter.keywords_received == []


def test_list_jobs_returns_every_stored_job(make_listing: MakeListing) -> None:
    job_store = InMemoryJobStore()
    listings = [make_listing(source_job_id=job_id) for job_id in ("a", "b")]
    asyncio.run(job_store.save_listings(listings, NOW))
    client = TestClient(app_with([], job_store))

    response = client.get("/jobs")

    assert response.status_code == 200
    assert [job["id"] for job in response.json()["jobs"]] == [1, 2]


def test_a_store_failure_gives_a_plain_500(backend_engineer: Listing) -> None:
    adapter = RecordingAdapter("himalayas", (backend_engineer,))
    app = app_with([adapter], UnreachableJobStore())
    client = TestClient(app, raise_server_exceptions=False)

    response = client.post("/searches", json={"keywords": "python developer"})

    assert response.status_code == 500
    assert "Traceback" not in response.text


def test_the_handlers_take_the_sources_and_store_the_lifespan_put_on_app_state(
    backend_engineer: Listing,
) -> None:
    app = FastAPI()
    app.include_router(router)
    app.state.source_adapters = (RecordingAdapter("himalayas", (backend_engineer,)),)
    app.state.job_store = InMemoryJobStore()
    client = TestClient(app)

    client.post("/searches", json={"keywords": "python developer"})
    response = client.get("/jobs")

    [job] = response.json()["jobs"]
    assert job["attributions"] == [{"source": "himalayas", "url": JOB_URL}]
    assert job["first_seen_at"].endswith("Z")
