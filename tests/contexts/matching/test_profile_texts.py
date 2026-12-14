"""What retrieval, Rerank and the Judge read of a Profile."""

import json

from jobler.contexts.candidate.profile import Contact, Profile
from jobler.contexts.matching.profile_texts import (
    judged_profile_json,
    keyword_phrases,
    profile_query_text,
)

PROFILE = Profile(
    title="Backend Engineer",
    skills=("Python", "FastAPI"),
    contact=Contact(
        name="Jane Doe",
        email="jane@example.test",
        phone="+1 555 0100",
        location="Dubai, UAE",
        links=("https://example.test/jane",),
    ),
)


def test_the_keyword_phrases_are_the_title_and_each_skill() -> None:
    assert keyword_phrases(PROFILE) == ("Backend Engineer", "Python", "FastAPI")


def test_the_judged_profile_keeps_only_the_contact_location() -> None:
    judged_json = judged_profile_json(PROFILE)
    judged = json.loads(judged_json)

    assert judged["contact"] == {"location": "Dubai, UAE"}
    assert "Jane" not in judged_json
    assert "jane@example.test" not in judged_json
    assert "555" not in judged_json
    assert judged["location_preferences"]["remote"] == "anywhere"


def test_the_query_text_labels_the_fields_it_has() -> None:
    assert profile_query_text(PROFILE) == "Title: Backend Engineer\nSkills: Python, FastAPI"


def test_the_query_text_labels_every_field() -> None:
    profile = Profile(
        title="Backend Engineer",
        seniority="senior",
        years_of_experience=8,
        skills=("Python",),
        summary="Builds APIs.",
    )

    assert profile_query_text(profile) == (
        "Title: Backend Engineer\nSeniority: senior\nYears of experience: 8\n"
        "Skills: Python\nSummary: Builds APIs."
    )
