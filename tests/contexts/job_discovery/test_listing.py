"""Tests for the Listing: one job as a single Source reports it."""

from collections.abc import Callable
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone

import pytest

from jobler.contexts.job_discovery.listing import Listing


def test_listings_with_the_same_source_and_job_id_are_equal(
    make_listing: Callable[..., Listing],
) -> None:
    original = make_listing(description="Build APIs.")
    edited_at_source = make_listing(description="Build APIs and pipelines.")

    assert original == edited_at_source
    assert len({original, edited_at_source}) == 1


def test_the_same_job_id_from_two_sources_gives_two_listings(
    make_listing: Callable[..., Listing],
) -> None:
    assert make_listing(source="himalayas") != make_listing(source="remotive")


@pytest.mark.parametrize("field_name", ["source", "source_job_id", "title", "url"])
@pytest.mark.parametrize("blank_value", ["", "   "])
def test_a_listing_refuses_a_blank_required_field(
    make_listing: Callable[..., Listing], field_name: str, blank_value: str
) -> None:
    with pytest.raises(ValueError, match=field_name):
        make_listing(**{field_name: blank_value})


def test_a_listing_refuses_a_posting_date_without_a_timezone(
    make_listing: Callable[..., Listing],
) -> None:
    with pytest.raises(ValueError, match="posted_at"):
        make_listing(posted_at=datetime(2026, 12, 1))  # noqa: DTZ001 - the naive date is the input under test


def test_a_listing_accepts_a_posting_date_in_any_timezone(
    make_listing: Callable[..., Listing],
) -> None:
    gulf_time = timezone(timedelta(hours=4))

    four_am_in_the_gulf = datetime(2026, 12, 1, 4, tzinfo=gulf_time)
    same_instant_in_utc = datetime(2026, 12, 1, tzinfo=UTC)

    listing = make_listing(posted_at=four_am_in_the_gulf)

    assert listing.posted_at == same_instant_in_utc


def test_a_listing_cannot_be_changed(make_listing: Callable[..., Listing]) -> None:
    listing = make_listing()

    with pytest.raises(FrozenInstanceError):
        listing.title = "Changed"  # ty: ignore[invalid-assignment] - the refused change is the input under test


NOW = datetime(2026, 12, 14, tzinfo=UTC)
ONE_DAY = timedelta(days=1)


def test_expires_at_defaults_to_none(make_listing: Callable[..., Listing]) -> None:
    assert make_listing().expires_at is None


def test_an_expiry_date_without_a_timezone_is_refused(
    make_listing: Callable[..., Listing],
) -> None:
    with pytest.raises(ValueError, match="expires_at must have a timezone"):
        make_listing(expires_at=datetime(2027, 1, 1))  # noqa: DTZ001 - the missing timezone is the point


@pytest.mark.parametrize(
    ("expires_at", "has_expired"),
    [(None, False), (NOW + ONE_DAY, False), (NOW, True), (NOW - ONE_DAY, True)],
)
def test_has_expired_by(
    make_listing: Callable[..., Listing], expires_at: datetime | None, *, has_expired: bool
) -> None:
    assert make_listing(expires_at=expires_at).has_expired_by(NOW) is has_expired
