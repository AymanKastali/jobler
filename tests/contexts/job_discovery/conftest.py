"""Fixtures shared by the Job Discovery tests."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest

from jobler.contexts.job_discovery.listing import Listing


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
            "posted_at": datetime(2026, 12, 1, tzinfo=UTC),
        }
        return Listing(**(fields | overrides))

    return build
