"""Tests for the Himalayas adapter: Himalayas' search results translated into Listings."""

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import respx
from source_adapter_contract import SourceAdapterContract

from jobler.contexts.job_discovery.source_adapter import SourceAdapter, SourceFetchError
from jobler.contexts.job_discovery.sources.himalayas import HIMALAYAS_TERMS, HimalayasAdapter
from jobler.infrastructure.http_client import PacedHttpClient

SEARCH_URL = "https://himalayas.app/jobs/api/search"
JOB_GUID = "https://himalayas.app/companies/acme/jobs/backend-engineer"
FULL_PAGE_SIZE = 20


def himalayas_job(**overrides: Any) -> dict[str, Any]:  # noqa: ANN401 - each override is any job field
    """A job object shaped like Himalayas' real ones, with synthetic values."""
    guid = overrides.get("guid", JOB_GUID)
    job: dict[str, Any] = {
        "guid": guid,
        "title": "Backend Engineer",
        "excerpt": "Build APIs for a small team.",
        "companyName": "Acme",
        "locationRestrictions": [],
        "description": "<p>Build APIs.</p>",
        "pubDate": 1796083200,  # 2026-12-01 00:00 UTC
        "expiryDate": 1798761600,  # 2027-01-01 00:00 UTC
        "applicationLink": f"{guid}?utm_source=api",
    }
    return job | overrides


def job_with_id(number: int) -> dict[str, Any]:
    return himalayas_job(guid=f"https://himalayas.app/companies/acme/jobs/job-{number}")


def serve_pages(respx_mock: respx.MockRouter, pages: list[list[dict[str, Any]]]) -> respx.Route:
    """Serve each list of jobs as one search page; every page after them is empty."""

    def answer(request: httpx.Request) -> httpx.Response:
        page_number = int(request.url.params["page"])
        is_beyond_last_page = page_number > len(pages)
        jobs = [] if is_beyond_last_page else pages[page_number - 1]
        body = {"offset": 0, "limit": FULL_PAGE_SIZE, "totalCount": len(jobs), "jobs": jobs}
        return httpx.Response(200, json=body)

    route = respx_mock.get(SEARCH_URL)
    route.side_effect = answer
    return route


class InstantTime:
    """A clock and a sleep where every sleep passes at once, so pacing costs the tests nothing."""

    def __init__(self) -> None:
        self.now = 0.0

    async def sleep(self, seconds: float) -> None:
        self.now += seconds

    def clock(self) -> float:
        return self.now


def adapter() -> HimalayasAdapter:
    time = InstantTime()
    http_client = PacedHttpClient(
        HIMALAYAS_TERMS.max_requests_per_minute, sleep=time.sleep, clock=time.clock
    )
    return HimalayasAdapter(http_client)


class TestHimalayasAdapterMeetsTheContract(SourceAdapterContract):
    def build_adapter(self) -> SourceAdapter:
        return adapter()

    def serve_one_job(self, respx_mock: respx.MockRouter) -> str:
        serve_pages(respx_mock, [[himalayas_job()]])
        return JOB_GUID

    def serve_one_job_twice(self, respx_mock: respx.MockRouter) -> str:
        serve_pages(respx_mock, [[himalayas_job()], [himalayas_job()]])
        return JOB_GUID

    def serve_no_jobs(self, respx_mock: respx.MockRouter) -> None:
        serve_pages(respx_mock, [])

    def serve_server_error(self, respx_mock: respx.MockRouter) -> None:
        respx_mock.get(SEARCH_URL).respond(500)


async def test_a_job_becomes_a_listing_field_by_field(respx_mock: respx.MockRouter) -> None:
    serve_pages(respx_mock, [[himalayas_job()]])

    [listing] = await adapter().fetch_listings("python")

    assert listing.source == "himalayas"
    assert listing.source_job_id == JOB_GUID
    assert listing.url == JOB_GUID
    assert (listing.title, listing.company) == ("Backend Engineer", "Acme")
    assert listing.description == "<p>Build APIs.</p>"
    assert listing.posted_at == datetime(2026, 12, 1, tzinfo=UTC)
    assert listing.location == "Remote, worldwide"
    assert listing.expires_at == datetime(2027, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize("restrictions", [[], None, "missing"])
async def test_a_job_open_worldwide_reads_remote_worldwide(
    respx_mock: respx.MockRouter, restrictions: list[str] | str | None
) -> None:
    job = himalayas_job(locationRestrictions=restrictions)
    if restrictions == "missing":
        del job["locationRestrictions"]
    serve_pages(respx_mock, [[job]])

    [listing] = await adapter().fetch_listings("python")

    assert listing.location == "Remote, worldwide"


@pytest.mark.parametrize("expiry_date", [None, "missing"])
async def test_a_job_without_an_expiry_date_never_expires(
    respx_mock: respx.MockRouter, expiry_date: str | None
) -> None:
    job = himalayas_job(expiryDate=expiry_date)
    if expiry_date == "missing":
        del job["expiryDate"]
    serve_pages(respx_mock, [[job]])

    [listing] = await adapter().fetch_listings("python")

    assert listing.expires_at is None


async def test_a_job_limited_to_countries_names_them(respx_mock: respx.MockRouter) -> None:
    serve_pages(respx_mock, [[himalayas_job(locationRestrictions=["Canada", "United Kingdom"])]])

    [listing] = await adapter().fetch_listings("python")

    assert listing.location == "Remote: Canada, United Kingdom"


async def test_the_keywords_and_page_reach_himalayas(respx_mock: respx.MockRouter) -> None:
    route = serve_pages(respx_mock, [])

    await adapter().fetch_listings("python developer")

    assert dict(route.calls[0].request.url.params) == {"q": "python developer", "page": "1"}


async def test_a_short_page_does_not_end_the_walk(respx_mock: respx.MockRouter) -> None:
    route = serve_pages(respx_mock, [[job_with_id(1)], [job_with_id(2)]])

    listings = await adapter().fetch_listings("python")

    assert len(listings) == 2
    assert route.call_count == 3


async def test_the_walk_stops_after_five_pages(respx_mock: respx.MockRouter) -> None:
    pages = [
        [job_with_id(page * FULL_PAGE_SIZE + slot) for slot in range(FULL_PAGE_SIZE)]
        for page in range(6)
    ]
    route = serve_pages(respx_mock, pages)

    listings = await adapter().fetch_listings("python")

    assert len(listings) == 100
    assert route.call_count == 5


async def test_a_job_on_two_pages_comes_back_once(respx_mock: respx.MockRouter) -> None:
    first, second = job_with_id(1), job_with_id(2)
    serve_pages(respx_mock, [[first], [first, second]])

    listings = await adapter().fetch_listings("python")

    assert [listing.source_job_id for listing in listings] == [first["guid"], second["guid"]]


async def test_a_job_that_cannot_be_a_listing_is_skipped(respx_mock: respx.MockRouter) -> None:
    blank_title = himalayas_job(title="  ")
    no_guid = job_with_id(2)
    del no_guid["guid"]
    no_posting_date = job_with_id(3) | {"pubDate": None}
    not_an_object = "a job"
    good = job_with_id(4)
    serve_pages(respx_mock, [[blank_title, no_guid, no_posting_date, not_an_object, good]])

    listings = await adapter().fetch_listings("python")

    assert [listing.source_job_id for listing in listings] == [good["guid"]]


@pytest.mark.parametrize(
    "malformed",
    [
        {"title": None},
        {"guid": 42},
        {"companyName": None},
        {"description": None},
        {"locationRestrictions": "United States"},
        {"pubDate": 10**20},
        {"expiryDate": "soon"},
    ],
)
async def test_a_job_with_a_wrongly_typed_field_is_skipped(
    respx_mock: respx.MockRouter, malformed: dict[str, Any]
) -> None:
    good = job_with_id(2)
    serve_pages(respx_mock, [[himalayas_job(**malformed), good]])

    listings = await adapter().fetch_listings("python")

    assert [listing.source_job_id for listing in listings] == [good["guid"]]


@pytest.mark.parametrize("body", [[], {"jobs": None}, {"comments": "no jobs key"}])
async def test_a_body_without_a_jobs_list_raises(
    respx_mock: respx.MockRouter, body: object
) -> None:
    respx_mock.get(SEARCH_URL).respond(json=body)

    with pytest.raises(SourceFetchError):
        await adapter().fetch_listings("python")


class FetcherReturning:
    """A JsonFetcher that answers the first page with one body, with no HTTP at all."""

    def __init__(self, body: object) -> None:
        self.body = body

    async def fetch_json(self, url: str, params: Mapping[str, str | int]) -> object:  # noqa: ARG002 - the URL is Himalayas' own
        return self.body if params["page"] == 1 else {"jobs": []}


async def test_the_adapter_reads_from_any_json_fetcher() -> None:
    fetcher = FetcherReturning({"jobs": [himalayas_job()]})

    listings = await HimalayasAdapter(fetcher).fetch_listings("python")

    assert [listing.source_job_id for listing in listings] == [JOB_GUID]
