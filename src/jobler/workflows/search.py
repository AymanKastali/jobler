"""Fetching for a Search: every Source for every query, with the open Listings kept as Jobs."""

import asyncio
import logging
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from jobler.contexts.job_discovery.job_store import JobStore, StoredJob
from jobler.contexts.job_discovery.listing import Listing
from jobler.contexts.job_discovery.source_adapter import (
    SourceAdapter,
    SourceFetchError,
    SourceQuery,
)

# Design §16: a Job that no Search has seen for 30 days is deleted.
UNSEEN_JOB_RETENTION = timedelta(days=30)

_logger = logging.getLogger(__name__)


async def delete_expired_jobs(job_store: JobStore, now: datetime) -> None:
    """Delete the Jobs expired by now, and the Jobs no Search has seen for the retention."""
    await job_store.delete_expired(now, UNSEEN_JOB_RETENTION)


async def fetch_and_store_listings(
    queries: Sequence[SourceQuery],
    source_adapters: Sequence[SourceAdapter],
    job_store: JobStore,
    now: datetime,
) -> FetchResult:
    """Fetch every Source for every query at once, store the open Listings, and report failures.

    Each adapter's paced client keeps its Source's rate. A Source that fails any query is a
    failed Source for this fetch, and the Listings its other queries returned are still stored.
    """
    source_fetches = await asyncio.gather(
        *(_fetch(adapter, query) for adapter in source_adapters for query in queries)
    )
    failed_sources = _failed_sources(source_fetches)
    fetched_listings = _distinct_listings(source_fetches)
    open_listings = [listing for listing in fetched_listings if not listing.has_expired_by(now)]
    stored_jobs = await job_store.save_listings(open_listings, seen_at=now)
    return FetchResult(
        stored_jobs=stored_jobs,
        listing_count_by_source=_listing_count_by_source(fetched_listings, failed_sources),
        failed_sources=failed_sources,
    )


@dataclass(frozen=True)
class FetchResult:
    """The Jobs one fetch stored, each answering Source's Listing count, and the failed Sources."""

    stored_jobs: tuple[StoredJob, ...]
    listing_count_by_source: Mapping[str, int]  # Only the Sources that did not fail.
    failed_sources: tuple[str, ...]


async def _fetch(adapter: SourceAdapter, query: SourceQuery) -> _SourceFetch:
    """Fetch one query from one Source; only a Source failure is caught, so the rest go on."""
    source = adapter.terms.source
    try:
        listings = await adapter.fetch_listings(query)
    except SourceFetchError:
        # The Search only names the Source; the log keeps the cause, to find out why.
        _logger.warning("Source %s failed", source, exc_info=True)
        return _SourceFetch(source=source, listings=(), has_failed=True)
    return _SourceFetch(source=source, listings=listings, has_failed=False)


def _failed_sources(source_fetches: Sequence[_SourceFetch]) -> tuple[str, ...]:
    failed = (fetch.source for fetch in source_fetches if fetch.has_failed)
    return tuple(dict.fromkeys(failed))


def _distinct_listings(source_fetches: Sequence[_SourceFetch]) -> list[Listing]:
    """Every fetched Listing once, in fetch order: two queries often find the same job."""
    listings = (listing for fetch in source_fetches for listing in fetch.listings)
    return list(dict.fromkeys(listings))


def _listing_count_by_source(
    listings: Sequence[Listing], failed_sources: Sequence[str]
) -> Counter[str]:
    return Counter(listing.source for listing in listings if listing.source not in failed_sources)


@dataclass(frozen=True)
class _SourceFetch:
    """What one Source returned for one query: its Listings, or a failure."""

    source: str
    listings: tuple[Listing, ...]
    has_failed: bool
