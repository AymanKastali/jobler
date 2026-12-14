"""The guard that keeps the Postgres tests away from every database not made for them."""

import pytest
from postgres_test_database import require_test_database


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://jobler:jobler@localhost:5432/jobler",
        "postgresql+psycopg://jobler:jobler@localhost:5432/langfuse",
    ],
)
def test_a_database_not_named_for_tests_is_refused(url: str) -> None:
    with pytest.raises(ValueError, match="_test"):
        require_test_database(url)


def test_a_test_database_is_accepted() -> None:
    url = "postgresql+psycopg://jobler:jobler@localhost:5432/jobler_test"

    assert require_test_database(url) == url
