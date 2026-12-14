"""The Listing: one job as a single Source reports it.

A Listing is a fact the Source reported, so nothing edits it. It is identified by its Source and
that Source's own job ID: a re-fetch whose description the Source has edited is the same Listing.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

_REQUIRED_TEXT_FIELDS = ("source", "source_job_id", "title", "url")
_CURRENCY_CODE = re.compile(r"[A-Z]{3}")


def is_currency_code(text: str) -> bool:
    """Whether the text is a three-letter ISO 4217 currency code, in capitals."""
    return _CURRENCY_CODE.fullmatch(text) is not None


class Workplace(StrEnum):
    """Where the work happens."""

    REMOTE = "remote"
    HYBRID = "hybrid"
    ON_SITE = "on_site"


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
    workplace: Workplace = field(compare=False)
    posted_at: datetime = field(compare=False)
    expires_at: datetime | None = field(
        default=None, compare=False
    )  # None: the Source gives no expiry date.
    # ISO 3166-1 alpha-2 codes of the countries the job is open to; empty with no unknown country
    # means no restriction.
    countries: tuple[str, ...] = field(default=(), compare=False)
    # The Source named countries Jobler could not read, so an empty countries is not "anywhere".
    is_restricted_to_unknown_countries: bool = field(default=False, compare=False)
    salary: Salary | None = field(default=None, compare=False)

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


@dataclass(frozen=True)
class Salary:
    """The pay a Listing states: at least one amount, in an ISO 4217 currency."""

    minimum: Decimal | None
    maximum: Decimal | None
    currency: str
    is_yearly: bool  # False: per hour, day or month, which a yearly floor cannot compare with.

    def __post_init__(self) -> None:
        """Refuse a salary with no amount, and a currency that is not an ISO 4217 code."""
        has_no_amount = self.minimum is None and self.maximum is None
        if has_no_amount:
            message = "a salary needs a minimum or a maximum amount"
            raise ValueError(message)
        if not is_currency_code(self.currency):
            message = "a salary currency must be a three-letter ISO 4217 code"
            raise ValueError(message)

    @property
    def highest_amount(self) -> Decimal:
        """The maximum, or the minimum when only that is stated."""
        stated_amounts = [amount for amount in (self.minimum, self.maximum) if amount is not None]
        return max(stated_amounts)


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
