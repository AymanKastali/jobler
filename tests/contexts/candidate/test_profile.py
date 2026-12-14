"""The Profile, the Profile Draft and the extraction schema the LLM fills."""

import pytest
from pydantic import ValidationError

from jobler.contexts.candidate.profile import (
    LocationPreferences,
    Profile,
    ProfileDraft,
    ProfileExtraction,
)


def test_surrounding_spaces_are_stripped_and_empty_list_items_dropped() -> None:
    draft = ProfileDraft(
        title="  Backend Engineer ", skills=("Python", " ", ""), certifications=("",)
    )

    assert draft.title == "Backend Engineer"
    assert draft.skills == ("Python",)
    assert draft.certifications == ()


def test_skills_are_deduplicated_ignoring_case_keeping_the_first_spelling() -> None:
    draft = ProfileDraft(skills=("Python", "SQL", "python", "sql "))

    assert draft.skills == ("Python", "SQL")


def test_country_codes_are_upper_cased_and_deduplicated() -> None:
    preferences = LocationPreferences(
        preferred_countries=("ae", " AE", "nl"), work_authorised_countries=("gb",)
    )

    assert preferences.preferred_countries == ("AE", "NL")
    assert preferences.work_authorised_countries == ("GB",)


@pytest.mark.parametrize("code", ["UAE", "A", "1A"])
def test_a_country_that_is_not_two_letters_is_refused(code: str) -> None:
    with pytest.raises(ValidationError):
        LocationPreferences(preferred_countries=(code,))


def test_a_saved_profile_needs_a_title_but_a_draft_does_not() -> None:
    assert ProfileDraft(title="").title == ""
    with pytest.raises(ValidationError):
        Profile(title="")
    with pytest.raises(ValidationError):
        Profile(title="x" * 201)


@pytest.mark.parametrize("years", [-1, 61])
def test_years_of_experience_outside_0_to_60_is_refused(years: int) -> None:
    with pytest.raises(ValidationError):
        ProfileDraft(years_of_experience=years)


def test_the_extraction_schema_never_asks_for_location_preferences() -> None:
    schema_properties = ProfileExtraction.model_json_schema()["properties"]

    assert "location_preferences" not in schema_properties


def test_a_draft_starts_with_empty_location_preferences() -> None:
    assert ProfileDraft().location_preferences == LocationPreferences()
