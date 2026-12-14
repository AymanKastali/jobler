"""The Himalayas Source Adapter: translates Himalayas' job search results into Listings."""

import logging
from contextlib import suppress
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from jobler.contexts.job_discovery.country_codes import country_code
from jobler.contexts.job_discovery.listing import Listing, Salary, Workplace
from jobler.contexts.job_discovery.source_adapter import (
    JsonFetcher,
    SourceFetchError,
    SourceQuery,
    SourceTerms,
)
from jobler.infrastructure.http_client import HttpFetchError

# Himalayas allows 60 requests a minute with a key and an unstated lower rate without one.
HIMALAYAS_TERMS = SourceTerms(source="himalayas", max_requests_per_minute=30)

_SEARCH_URL = "https://himalayas.app/jobs/api/search"
_MAX_PAGES_PER_FETCH = 5  # 100 jobs at 20 a page.
# Himalayas lists remote jobs only.
_WORKPLACE = Workplace.REMOTE
_LISTED_WORKPLACES = frozenset({_WORKPLACE})
_REMOTE_WORLDWIDE_LOCATION = "Remote, worldwide"
_REMOTE_IN_COUNTRIES_PREFIX = "Remote: "
_YEARLY_SALARY_PERIOD = "annual"

_logger = logging.getLogger(__name__)


class HimalayasAdapter:
    """Fetches Listings from Himalayas' job search, page by page.

    The JSON fetcher it is given must keep the pace in HIMALAYAS_TERMS.
    """

    def __init__(self, json_fetcher: JsonFetcher) -> None:
        self._json_fetcher = json_fetcher

    @property
    def terms(self) -> SourceTerms:
        return HIMALAYAS_TERMS

    @property
    def listed_workplaces(self) -> frozenset[Workplace]:
        return _LISTED_WORKPLACES

    async def fetch_listings(self, query: SourceQuery) -> tuple[Listing, ...]:
        """Return the Listings Himalayas reports for the query, in its relevance order.

        Himalayas' search reads plain keywords, so the query's terms are joined by spaces.
        """
        keywords = " ".join(query.terms)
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
    restrictions = job.get("locationRestrictions")
    countries, is_restricted_to_unknown_countries = _countries_from(restrictions)
    return Listing(
        source=HIMALAYAS_TERMS.source,
        source_job_id=page_url,
        title=_text(job, "title"),
        company=_text(job, "companyName"),
        location=_location_from(restrictions),
        description=_text(job, "description"),
        url=page_url,
        workplace=_WORKPLACE,
        posted_at=_date_from(job["pubDate"]),
        expires_at=_optional_date_from(job.get("expiryDate")),
        countries=countries,
        is_restricted_to_unknown_countries=is_restricted_to_unknown_countries,
        salary=_salary_from(job),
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


def _countries_from(restrictions: object) -> tuple[tuple[str, ...], bool]:
    """The codes of the named countries, and whether every named country was unknown.

    An unknown name is dropped and logged. When every name is unknown, the job is open only to
    countries Jobler cannot read, which differs from a job open everywhere.
    """
    if not restrictions:
        return (), False
    if not isinstance(restrictions, list):
        message = "locationRestrictions must be a list of countries"
        raise TypeError(message)
    codes: list[str] = []
    for name in restrictions:
        code = country_code(name)
        if code is None:
            _logger.warning("Himalayas named an unknown country: %s", name)
            continue
        codes.append(code)
    every_name_was_unknown = not codes
    return tuple(codes), every_name_was_unknown


def _salary_from(job: dict[str, Any]) -> Salary | None:
    """The stated salary, or None when Himalayas gives no amount or no currency."""
    minimum = _optional_amount(job.get("minSalary"))
    maximum = _optional_amount(job.get("maxSalary"))
    currency = job.get("currency")
    if not currency:
        return None
    has_no_amount = minimum is None and maximum is None
    if has_no_amount:
        return None
    is_yearly = job.get("salaryPeriod") == _YEARLY_SALARY_PERIOD
    return Salary(minimum=minimum, maximum=maximum, currency=currency, is_yearly=is_yearly)


def _optional_amount(value: float | None) -> Decimal | None:
    if value is None:
        return None
    # Through str, so a float's binary noise never becomes part of the amount.
    return Decimal(str(value))


def _date_from(unix_seconds: float) -> datetime:
    return datetime.fromtimestamp(unix_seconds, tz=UTC)


def _optional_date_from(unix_seconds: float | None) -> datetime | None:
    if unix_seconds is None:
        return None
    return _date_from(unix_seconds)


def _first_of_each_identity(listings: list[Listing]) -> tuple[Listing, ...]:
    # Listings with the same identity are equal, and dict.fromkeys keeps the first of equal keys.
    return tuple(dict.fromkeys(listings))
