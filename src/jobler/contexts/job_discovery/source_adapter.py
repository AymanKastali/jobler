"""The Source Adapter Protocol: what every Source's adapter promises the rest of Jobler.

An adapter returns the Listings its Source reports for a query, in the Source's order and
with no identity repeated. A failed fetch raises SourceFetchError instead of returning part of a
list; a single job the adapter cannot turn into a valid Listing is skipped.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from jobler.contexts.job_discovery.listing import Listing, Workplace


class SourceAdapter(Protocol):
    """Fetches one Source's jobs as Listings, honouring that Source's Terms."""

    @property
    def terms(self) -> SourceTerms: ...

    @property
    def listed_workplaces(self) -> frozenset[Workplace]:
        """The workplaces of the jobs this Source lists, so a Search knows what it can find."""
        ...

    async def fetch_listings(self, query: SourceQuery) -> tuple[Listing, ...]:
        """The Listings for the query, which the adapter writes in its Source's own syntax."""
        ...


@dataclass(frozen=True)
class SourceQuery:
    """One query a Search sends every Source: a title, alone or with key skills."""

    terms: tuple[str, ...]


class JsonFetcher(Protocol):
    """Fetches a URL and reads its body as JSON; what an adapter needs from HTTP."""

    async def fetch_json(self, url: str, params: Mapping[str, str | int]) -> object:
        """Return the parsed body, or raise jobler.infrastructure.http_client.HttpFetchError."""
        ...


@dataclass(frozen=True)
class SourceTerms:
    """A Source's terms for programmatic access, as far as fetching reads them."""

    source: str
    max_requests_per_minute: int


def source_key(source: str) -> str:
    """A Source's name as Source names are compared: ignoring case."""
    return source.casefold()


class SourceFetchError(Exception):
    """A Source could not be reached, or answered with something that is not a page of jobs."""

    def __init__(self, source: str) -> None:
        super().__init__(f"could not fetch jobs from {source}")
