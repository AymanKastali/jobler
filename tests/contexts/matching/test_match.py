"""The Match: the Judge's typed verdict on one Job."""

import pytest
from pydantic import ValidationError

from jobler.contexts.matching.match import Fit, Match

VALID = {"score": 82, "seniority_fit": "strong", "location_fit": "unknown", "explanation": "Fits."}


def test_a_valid_match_reads_its_fits() -> None:
    match = Match.model_validate(VALID)

    assert (match.seniority_fit, match.location_fit) == (Fit.STRONG, Fit.UNKNOWN)
    assert match.matched_skills == ()


@pytest.mark.parametrize("score", [-1, 101])
def test_a_score_outside_0_to_100_is_refused(score: int) -> None:
    with pytest.raises(ValidationError):
        Match.model_validate(VALID | {"score": score})


@pytest.mark.parametrize("explanation", ["   ", "x" * 1_001])
def test_an_empty_or_overlong_explanation_is_refused(explanation: str) -> None:
    with pytest.raises(ValidationError):
        Match.model_validate(VALID | {"explanation": explanation})


def test_skills_are_stripped_emptied_and_deduplicated_ignoring_case() -> None:
    match = Match.model_validate(VALID | {"matched_skills": [" Python ", "", "python", "SQL"]})

    assert match.matched_skills == ("Python", "SQL")
