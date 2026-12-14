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

    def __post_init__(self) -> None:
        """Refuse a blank identity, title or link, and a posting date with no timezone."""
        for field_name in _REQUIRED_TEXT_FIELDS:
            _refuse_blank(field_name, getattr(self, field_name))
        _refuse_posting_date_without_timezone(self.posted_at)


def _refuse_blank(field_name: str, text: str) -> None:
    is_blank = not text.strip()
    if is_blank:
        message = f"{field_name} must not be blank"
        raise ValueError(message)


def _refuse_posting_date_without_timezone(posted_at: datetime) -> None:
    # A date without a timezone names no single instant, so it cannot be compared or sorted.
    has_no_timezone = posted_at.utcoffset() is None
    if has_no_timezone:
        message = "posted_at must have a timezone"
        raise ValueError(message)
