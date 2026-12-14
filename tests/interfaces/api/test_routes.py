"""The API's Jobs endpoint, run against fakes: no Postgres, no network, no models."""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import FastAPI
from fastapi.testclient import TestClient

from jobler.contexts.job_discovery.in_memory_job_store import InMemoryJobStore
from jobler.contexts.job_discovery.job_store import JobStore
from jobler.contexts.job_discovery.listing import Listing, Salary, Workplace
from jobler.interfaces.api.dependencies import get_clock, get_job_store
from jobler.interfaces.api.routes import router

type MakeListing = Callable[..., Listing]

NOW = datetime(2026, 12, 14, 10, tzinfo=UTC)
JOB_URL = "https://himalayas.app/companies/acme/jobs/backend-engineer"


def app_with(job_store: JobStore) -> FastAPI:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_job_store] = lambda: job_store
    app.dependency_overrides[get_clock] = lambda: lambda: NOW
    return app


def test_list_jobs_returns_every_stored_job(make_listing: MakeListing) -> None:
    job_store = InMemoryJobStore()
    listings = [make_listing(source_job_id=job_id) for job_id in ("a", "b")]
    asyncio.run(job_store.save_listings(listings, NOW))
    client = TestClient(app_with(job_store))

    response = client.get("/jobs")

    assert response.status_code == 200
    assert [job["id"] for job in response.json()["jobs"]] == [1, 2]


def test_a_job_shows_every_field(make_listing: MakeListing) -> None:
    job_store = InMemoryJobStore()
    listing = make_listing(
        source_job_id="backend-engineer",
        location="Remote: Canada, United Kingdom",
        description="<p>Build APIs.</p>",
        url=JOB_URL,
        countries=("CA", "GB"),
        workplace=Workplace.REMOTE,
        salary=Salary(Decimal(75000), Decimal("90000.50"), "USD", is_yearly=True),
    )
    asyncio.run(job_store.save_listings([listing], NOW))
    client = TestClient(app_with(job_store))

    [job] = client.get("/jobs").json()["jobs"]

    assert job == {
        "id": 1,
        "title": "Backend Engineer",
        "company": "Acme",
        "location": "Remote: Canada, United Kingdom",
        "description": "<p>Build APIs.</p>",
        "countries": ["CA", "GB"],
        "workplace": "remote",
        "salary": {
            "minimum": "75000",
            "maximum": "90000.50",
            "currency": "USD",
            "is_yearly": True,
        },
        "posted_at": "2026-12-01T00:00:00Z",
        "first_seen_at": "2026-12-14T10:00:00Z",
        "last_seen_at": "2026-12-14T10:00:00Z",
        "attributions": [{"source": "himalayas", "url": JOB_URL}],
    }


def test_the_handler_takes_the_store_the_lifespan_put_on_app_state(
    make_listing: MakeListing,
) -> None:
    app = FastAPI()
    app.include_router(router)
    app.state.job_store = InMemoryJobStore()
    asyncio.run(app.state.job_store.save_listings([make_listing()], datetime.now(UTC)))
    client = TestClient(app)

    response = client.get("/jobs")

    [job] = response.json()["jobs"]
    assert job["first_seen_at"].endswith("Z")
