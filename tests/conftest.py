"""Fixtures shared across the tests."""

import os
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from postgres_test_database import (
    TEST_DATABASE_URL_VARIABLE,
    apply_migrations,
    require_test_database,
)

from jobler.contexts.job_discovery.listing import Listing, Workplace


@pytest.fixture
def make_listing() -> Callable[..., Listing]:
    """Build a valid Listing, with any field overridden by keyword."""

    def build(**overrides: Any) -> Listing:  # noqa: ANN401 - each override is any Listing field
        fields: dict[str, Any] = {
            "source": "himalayas",
            "source_job_id": "job-1",
            "title": "Backend Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Build APIs.",
            "url": "https://himalayas.app/jobs/job-1",
            "workplace": Workplace.REMOTE,
            "posted_at": datetime(2026, 12, 1, tzinfo=UTC),
        }
        return Listing(**(fields | overrides))

    return build


@pytest.fixture(scope="session")
def test_database_url() -> str:
    """The migrated test database, or a skip when none is given."""
    url = os.environ.get(TEST_DATABASE_URL_VARIABLE)
    if not url:
        pytest.skip(f"{TEST_DATABASE_URL_VARIABLE} is not set")
    require_test_database(url)
    apply_migrations(url)
    return url
