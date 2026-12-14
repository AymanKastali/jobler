"""The Listing: one job as a single Source reports it.

A Listing is a fact the Source reported, so nothing edits it. It is identified by its Source and
that Source's own job ID: a re-fetch whose description the Source has edited is the same Listing.
"""

from dataclasses import dataclass, field
from datetime import datetime

_REQUIRED_TEXT_FIELDS = ("source", "source_job_id", "title", "url")


@dataclass(frozen=True)
class Listing:
    """One job as a single Source reports it; equal to another Listing with the same identity."""

    source: str
    source_job_id: str
    title: str = field(compare=False)
    company: str = field(compare=False)
    location: str = field(compare=False)
    description: str = field(compare=False)
    url: str = field(compare=False)  # The job's page at the Source, also its Attribution link.
    posted_at: datetime = field(compare=False)
    expires_at: datetime | None = field(
        default=None, compare=False
    )  # None: the Source gives no expiry date.

    def __post_init__(self) -> None:
        """Refuse a blank identity, title or link, and a date with no timezone."""
        for field_name in _REQUIRED_TEXT_FIELDS:
            _refuse_blank(field_name, getattr(self, field_name))
        _refuse_date_without_timezone("posted_at", self.posted_at)
        if self.expires_at is not None:
            _refuse_date_without_timezone("expires_at", self.expires_at)

    def has_expired_by(self, now: datetime) -> bool:
        """Whether the Source's expiry date for this job is at or before now."""
        if self.expires_at is None:
            return False
        return self.expires_at <= now


def _refuse_blank(field_name: str, text: str) -> None:
    is_blank = not text.strip()
    if is_blank:
        message = f"{field_name} must not be blank"
        raise ValueError(message)


def _refuse_date_without_timezone(field_name: str, date: datetime) -> None:
    # A date without a timezone names no single instant, so it cannot be compared or sorted.
    has_no_timezone = date.utcoffset() is None
    if has_no_timezone:
        message = f"{field_name} must have a timezone"
        raise ValueError(message)
