"""The Job Store Protocol: where Jobs are kept between Searches, whatever keeps them."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from jobler.contexts.job_discovery.job import Job
from jobler.contexts.job_discovery.listing import Listing


class JobStore(Protocol):
    """Keeps Jobs, each with a storage ID and the dates its Listings were first and last seen."""

    async def save_listings(
        self, listings: Sequence[Listing], seen_at: datetime
    ) -> tuple[StoredJob, ...]:
        """Store each Listing, and return the Jobs holding them, in the Listings' order.

        A new identity becomes a new Job first and last seen at seen_at. A known identity has its
        fields updated (the Source may have edited them) and its Job last seen at seen_at.
        """
        ...

    async def list_jobs(self, now: datetime) -> tuple[StoredJob, ...]:
        """Every Job not expired by now, most recently posted first, ties broken by ID."""
        ...

    async def delete_expired(self, now: datetime, unseen_for: timedelta) -> int:
        """Delete every Job expired by now or not seen for longer than unseen_for; count them."""
        ...


@dataclass(frozen=True)
class StoredJob:
    """A Job as the store keeps it: the domain Job stays free of storage IDs and dates."""

    id: int
    job: Job
    first_seen_at: datetime
    last_seen_at: datetime
