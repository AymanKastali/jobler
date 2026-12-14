"""Tests for country names read as ISO 3166-1 alpha-2 codes."""

import pytest

from jobler.contexts.job_discovery.country_codes import country_code


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("United Kingdom", "GB"),
        ("Canada", "CA"),
        ("Atlantis", None),
        # Common names the ISO table spells otherwise ("Türkiye", "Russian Federation").
        ("Turkey", "TR"),
        ("Russia", "RU"),
        ("The Netherlands", "NL"),
        ("Kosovo", "XK"),
    ],
)
def test_a_country_name_reads_as_its_code_or_none(name: str, code: str | None) -> None:
    assert country_code(name) == code
