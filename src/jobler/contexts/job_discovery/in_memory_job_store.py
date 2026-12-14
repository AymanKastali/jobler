"""The in-memory Job Store: a dict-backed store for tests, gone when the process ends."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from itertools import count

from jobler.contexts.job_discovery.job import Job
from jobler.contexts.job_discovery.job_store import StoredJob
from jobler.contexts.job_discovery.listing import Listing


class InMemoryJobStore:
    """Keeps Jobs in a dict, one per Listing identity, with IDs counted from 1."""

    def __init__(self) -> None:
        # Listings with the same identity are equal, so a re-fetched Listing finds its Job.
        self._stored_jobs: dict[Listing, StoredJob] = {}
        self._next_ids = count(start=1)

    async def save_listings(
        self, listings: Sequence[Listing], seen_at: datetime
    ) -> tuple[StoredJob, ...]:
        return tuple(self._save_listing(listing, seen_at) for listing in listings)

    def _save_listing(self, listing: Listing, seen_at: datetime) -> StoredJob:
        known_job = self._stored_jobs.get(listing)
        stored = (
            self._new_job(listing, seen_at)
            if known_job is None
            else _seen_again(known_job, listing, seen_at)
        )
        self._stored_jobs[listing] = stored
        return stored

    def _new_job(self, listing: Listing, seen_at: datetime) -> StoredJob:
        return StoredJob(
            id=next(self._next_ids),
            job=Job((listing,)),
            first_seen_at=seen_at,
            last_seen_at=seen_at,
        )

    async def list_jobs(self, now: datetime) -> tuple[StoredJob, ...]:
        live_jobs = [
            stored for stored in self._stored_jobs.values() if not stored.job.has_expired_by(now)
        ]
        return tuple(sorted(live_jobs, key=_most_recently_posted_first))

    async def delete_expired(self, now: datetime, unseen_for: timedelta) -> int:
        listings_to_delete = [
            listing
            for listing, stored in self._stored_jobs.items()
            if _is_expired_or_long_unseen(stored, now, unseen_for)
        ]
        for listing in listings_to_delete:
            del self._stored_jobs[listing]
        return len(listings_to_delete)


def _seen_again(known_job: StoredJob, listing: Listing, seen_at: datetime) -> StoredJob:
    """The known Job, holding the Listing as the Source now reports it, last seen at seen_at."""
    return replace(known_job, job=Job((listing,)), last_seen_at=seen_at)


def _most_recently_posted_first(stored: StoredJob) -> tuple[float, int]:
    return (-stored.job.posted_at.timestamp(), stored.id)


def _is_expired_or_long_unseen(stored: StoredJob, now: datetime, unseen_for: timedelta) -> bool:
    has_expired = stored.job.has_expired_by(now)
    is_unseen_too_long = now - stored.last_seen_at > unseen_for
    return has_expired or is_unseen_too_long
