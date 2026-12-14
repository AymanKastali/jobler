"""Tests for the Job: one real opening, made of one or more Listings."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest

from jobler.contexts.job_discovery.job import Attribution, Job
from jobler.contexts.job_discovery.listing import Listing


def test_a_job_shows_its_first_listings_details(make_listing: Callable[..., Listing]) -> None:
    first = make_listing(title="Backend Engineer", company="Acme")
    second = make_listing(source="remotive", title="Python Developer", company="Acme Inc")

    job = Job(listings=(first, second))

    assert job.title == first.title
    assert job.company == first.company
    assert job.location == first.location
    assert job.description == first.description
    assert job.posted_at == first.posted_at


def test_a_job_gives_the_attribution_of_every_listing_in_order(
    make_listing: Callable[..., Listing],
) -> None:
    first = make_listing(source="himalayas", url="https://himalayas.app/jobs/job-1")
    second = make_listing(source="remotive", url="https://remotive.com/jobs/job-1")

    job = Job(listings=(first, second))

    assert job.attributions == (
        Attribution(source="himalayas", url="https://himalayas.app/jobs/job-1"),
        Attribution(source="remotive", url="https://remotive.com/jobs/job-1"),
    )


def test_a_job_needs_at_least_one_listing() -> None:
    with pytest.raises(ValueError, match="listings"):
        Job(listings=())


def test_a_job_has_expired_only_when_every_listing_has(
    make_listing: Callable[..., Listing],
) -> None:
    now = datetime(2026, 12, 14, tzinfo=UTC)
    yesterday = now - timedelta(days=1)
    expired = make_listing(source_job_id="job-1", expires_at=yesterday)
    open_ended = make_listing(source_job_id="job-2")
    also_expired = make_listing(source_job_id="job-3", expires_at=yesterday)

    assert not Job(listings=(expired, open_ended)).has_expired_by(now)
    assert Job(listings=(expired, also_expired)).has_expired_by(now)
