"""The Search: one on-demand run that fetches every Source's Listings and keeps them as Jobs."""

import asyncio
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from jobler.contexts.job_discovery.job_store import JobStore, StoredJob
from jobler.contexts.job_discovery.listing import Listing
from jobler.contexts.job_discovery.source_adapter import SourceAdapter, SourceFetchError

# Returns the current time as an aware UTC datetime.
type Clock = Callable[[], datetime]

# Design §16: a Job that no Search has seen for 30 days is deleted.
UNSEEN_JOB_RETENTION = timedelta(days=30)

_logger = logging.getLogger(__name__)


async def run_search(
    keywords: str,
    source_adapters: Sequence[SourceAdapter],
    job_store: JobStore,
    clock: Clock,
    retention: timedelta,
) -> SearchResult:
    """Fetch every Source for the keywords, store the open Listings, and report failed Sources.

    Expired Jobs and Jobs unseen for longer than retention are deleted first. A Source that
    cannot be reached never fails the Search: it is listed in failed_sources instead.
    """
    now = clock()
    await job_store.delete_expired(now, retention)
    source_fetches = await asyncio.gather(
        *(_fetch_source(adapter, keywords) for adapter in source_adapters)
    )
    open_listings = _listings_still_open(source_fetches, now)
    stored_jobs = await job_store.save_listings(open_listings, seen_at=now)
    failed_sources = tuple(fetch.source for fetch in source_fetches if fetch.has_failed)
    return SearchResult(jobs=stored_jobs, failed_sources=failed_sources)


async def _fetch_source(adapter: SourceAdapter, keywords: str) -> _SourceFetch:
    """Fetch one Source; only a Source failure is caught, so it never cancels the other fetches."""
    source = adapter.terms.source
    try:
        listings = await adapter.fetch_listings(keywords)
    except SourceFetchError:
        # The response only names the Source; the log keeps the cause, to find out why.
        _logger.warning("Source %s failed", source, exc_info=True)
        return _SourceFetch.failed(source)
    return _SourceFetch.fetched(source, listings)


def _listings_still_open(source_fetches: Sequence[_SourceFetch], now: datetime) -> list[Listing]:
    open_listings: list[Listing] = []
    for fetch in source_fetches:
        open_listings.extend(
            listing for listing in fetch.listings if not listing.has_expired_by(now)
        )
    return open_listings


@dataclass(frozen=True)
class SearchResult:
    """The Jobs a Search found, in each Source's order, and the Sources it could not reach."""

    jobs: tuple[StoredJob, ...]
    failed_sources: tuple[str, ...]


@dataclass(frozen=True)
class _SourceFetch:
    """What one Source returned to a Search: its Listings, or a failure."""

    source: str
    listings: tuple[Listing, ...]
    has_failed: bool

    @classmethod
    def fetched(cls, source: str, listings: tuple[Listing, ...]) -> _SourceFetch:
        """The Source answered with these Listings."""
        return cls(source=source, listings=listings, has_failed=False)

    @classmethod
    def failed(cls, source: str) -> _SourceFetch:
        """The Source could not be reached, so it gave no Listings."""
        return cls(source=source, listings=(), has_failed=True)
