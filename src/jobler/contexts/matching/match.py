"""The Match: the Judge's verdict on one Job for the Profile, a Match Score and Match Reasons."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from jobler.contexts.candidate.profile import UniqueTexts

MIN_MATCH_SCORE = 0
MAX_MATCH_SCORE = 100
MAX_EXPLANATION_CHARACTERS = 1_000


class Fit(StrEnum):
    """How well one side of a Job suits the Profile; unknown when the Job does not say."""

    STRONG = "strong"
    PARTIAL = "partial"
    WEAK = "weak"
    UNKNOWN = "unknown"


class Match(BaseModel):
    """The Judge's structured answer, and the API's body for it."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)

    score: int = Field(ge=MIN_MATCH_SCORE, le=MAX_MATCH_SCORE)
    matched_skills: UniqueTexts = ()
    missing_skills: UniqueTexts = ()
    seniority_fit: Fit
    location_fit: Fit
    explanation: str = Field(min_length=1, max_length=MAX_EXPLANATION_CHARACTERS)
