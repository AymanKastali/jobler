"""The Job: one real opening, made of one or more Listings.

Until Deduplication every Job has exactly one Listing. A Job still holds a collection, so the
store keeps its shape when Deduplication arrives; Deduplication then replaces the rule that the
first Listing supplies the Job's details.
"""

from dataclasses import dataclass
from datetime import datetime

from jobler.contexts.job_discovery.listing import Listing


@dataclass(frozen=True)
class Job:
    """One real opening, showing its first Listing's details and every Listing's Attribution."""

    listings: tuple[Listing, ...]

    def __post_init__(self) -> None:
        """Refuse a Job with no Listings: an opening nobody reported does not exist."""
        has_no_listings = not self.listings
        if has_no_listings:
            message = "listings must hold at least one Listing"
            raise ValueError(message)

    @property
    def title(self) -> str:
        return self._first_listing.title

    @property
    def company(self) -> str:
        return self._first_listing.company

    @property
    def location(self) -> str:
        return self._first_listing.location

    @property
    def description(self) -> str:
        return self._first_listing.description

    @property
    def posted_at(self) -> datetime:
        return self._first_listing.posted_at

    def has_expired_by(self, now: datetime) -> bool:
        """Whether every Listing has expired by now: one live Listing keeps the opening open."""
        return all(listing.has_expired_by(now) for listing in self.listings)

    @property
    def attributions(self) -> tuple[Attribution, ...]:
        """The "via [Source]" link of every Listing, in the Listings' order."""
        return tuple(
            Attribution(source=listing.source, url=listing.url) for listing in self.listings
        )

    @property
    def _first_listing(self) -> Listing:
        return self.listings[0]


@dataclass(frozen=True)
class Attribution:
    """The visible "via [Source]" link that one Listing's Source Terms require."""

    source: str
    url: str
