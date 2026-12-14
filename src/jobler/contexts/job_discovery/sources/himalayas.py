"""The Himalayas Source Adapter: translates Himalayas' job search results into Listings."""

from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

from jobler.contexts.job_discovery.listing import Listing
from jobler.contexts.job_discovery.source_adapter import JsonFetcher, SourceFetchError, SourceTerms
from jobler.infrastructure.http_client import HttpFetchError

# Himalayas allows 60 requests a minute with a key and an unstated lower rate without one.
HIMALAYAS_TERMS = SourceTerms(source="himalayas", max_requests_per_minute=30)

_SEARCH_URL = "https://himalayas.app/jobs/api/search"
_MAX_PAGES_PER_FETCH = 5  # 100 jobs at 20 a page.
_REMOTE_WORLDWIDE_LOCATION = "Remote, worldwide"
_REMOTE_IN_COUNTRIES_PREFIX = "Remote: "


class HimalayasAdapter:
    """Fetches Listings from Himalayas' job search, page by page.

    The JSON fetcher it is given must keep the pace in HIMALAYAS_TERMS.
    """

    def __init__(self, json_fetcher: JsonFetcher) -> None:
        self._json_fetcher = json_fetcher

    @property
    def terms(self) -> SourceTerms:
        return HIMALAYAS_TERMS

    async def fetch_listings(self, keywords: str) -> tuple[Listing, ...]:
        """Return the Listings Himalayas reports for the keywords, in its relevance order."""
        listings: list[Listing] = []
        for page_number in range(1, _MAX_PAGES_PER_FETCH + 1):
            jobs = await self._fetch_page(keywords, page_number)
            # A short page may not be the last (Himalayas' docs); only an empty one is.
            is_past_the_last_page = not jobs
            if is_past_the_last_page:
                break
            listings.extend(_listings_from(jobs))
        return _first_of_each_identity(listings)

    async def _fetch_page(self, keywords: str, page_number: int) -> list[Any]:
        search_params = {"q": keywords, "page": page_number}
        try:
            body = await self._json_fetcher.fetch_json(_SEARCH_URL, search_params)
        except HttpFetchError as error:
            raise SourceFetchError(HIMALAYAS_TERMS.source) from error
        return _jobs_in(body)


def _jobs_in(body: object) -> list[Any]:
    if not isinstance(body, dict):
        raise SourceFetchError(HIMALAYAS_TERMS.source)
    jobs = body.get("jobs")
    if not isinstance(jobs, list):
        raise SourceFetchError(HIMALAYAS_TERMS.source)
    return jobs


def _listings_from(jobs: list[Any]) -> list[Listing]:
    listings: list[Listing] = []
    for job in jobs:
        # One malformed job must not cost the Candidate the rest of the page.
        with suppress(KeyError, TypeError, ValueError, OverflowError):
            listings.append(_listing_from(job))
    return listings


def _listing_from(job: object) -> Listing:
    if not isinstance(job, dict):
        message = "a job must be an object"
        raise TypeError(message)
    page_url = _text(job, "guid")  # Himalayas' unique ID is the job's page URL.
    return Listing(
        source=HIMALAYAS_TERMS.source,
        source_job_id=page_url,
        title=_text(job, "title"),
        company=_text(job, "companyName"),
        location=_location_from(job.get("locationRestrictions")),
        description=_text(job, "description"),
        url=page_url,
        posted_at=_date_from(job["pubDate"]),
        expires_at=_optional_date_from(job.get("expiryDate")),
    )


def _text(job: dict[str, Any], key: str) -> str:
    value = job[key]
    if not isinstance(value, str):
        message = f"{key} must be text"
        raise TypeError(message)
    return value


def _location_from(countries: object) -> str:
    if not countries:
        return _REMOTE_WORLDWIDE_LOCATION
    if not isinstance(countries, list):
        message = "locationRestrictions must be a list of countries"
        raise TypeError(message)
    return _REMOTE_IN_COUNTRIES_PREFIX + ", ".join(countries)


def _date_from(unix_seconds: float) -> datetime:
    return datetime.fromtimestamp(unix_seconds, tz=UTC)


def _optional_date_from(unix_seconds: float | None) -> datetime | None:
    if unix_seconds is None:
        return None
    return _date_from(unix_seconds)


def _first_of_each_identity(listings: list[Listing]) -> tuple[Listing, ...]:
    # Listings with the same identity are equal, and dict.fromkeys keeps the first of equal keys.
    return tuple(dict.fromkeys(listings))
