"""The Profile: what Jobler knows about the Candidate.

The LLM fills a ProfileExtraction from the Original CV. A ProfileDraft adds the Location
Preferences, which only the Candidate chooses. A Profile is a draft the Candidate saved, so it needs
a title. Every text is stripped of surrounding spaces, and empty list items are dropped.
"""

import re
from collections.abc import Iterable
from enum import StrEnum
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

MAX_TITLE_CHARACTERS = 200
MAX_YEARS_OF_EXPERIENCE = 60

_COUNTRY_CODE = re.compile(r"[A-Z]{2}")


def _without_empty_texts(texts: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(text for text in texts if text)


def unique_ignoring_case(texts: Iterable[str]) -> tuple[str, ...]:
    """Keep the first spelling of each text, so "Python" and "python" count once."""
    first_spelling_by_folded_text: dict[str, str] = {}
    for text in texts:
        first_spelling_by_folded_text.setdefault(text.casefold(), text)
    return tuple(first_spelling_by_folded_text.values())


def _as_country_codes(texts: tuple[str, ...]) -> tuple[str, ...]:
    """Upper-case each ISO 3166-1 alpha-2 code, refuse any other text and drop repeats."""
    country_codes = tuple(text.upper() for text in texts)
    for country_code in country_codes:
        is_two_letters = _COUNTRY_CODE.fullmatch(country_code) is not None
        if not is_two_letters:
            message = "a country must be a two-letter ISO 3166-1 code"
            raise ValueError(message)
    return tuple(dict.fromkeys(country_codes))


type CleanTexts = Annotated[tuple[str, ...], AfterValidator(_without_empty_texts)]
type UniqueTexts = Annotated[CleanTexts, AfterValidator(unique_ignoring_case)]
type CountryCodes = Annotated[CleanTexts, AfterValidator(_as_country_codes)]


class Seniority(StrEnum):
    JUNIOR = "junior"
    MID = "mid"
    SENIOR = "senior"
    LEAD = "lead"
    EXECUTIVE = "executive"


class RemotePreference(StrEnum):
    ANYWHERE = "anywhere"
    PREFERRED_COUNTRIES_ONLY = "preferred_countries_only"
    NOT_WANTED = "not_wanted"


class _ProfilePart(BaseModel):
    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)


class Contact(_ProfilePart):
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    location: str | None = None  # Where the Candidate lives now, as the CV states it.
    links: CleanTexts = ()


class ExperienceEntry(_ProfilePart):
    employer: str | None = None
    role: str | None = None
    location: str | None = None
    start: str | None = None  # Dates stay as the CV writes them ("03/2021", "Spring 2020").
    end: str | None = None
    highlights: CleanTexts = ()


class EducationEntry(_ProfilePart):
    institution: str | None = None
    qualification: str | None = None
    field_of_study: str | None = None
    start: str | None = None
    end: str | None = None


class LanguageSkill(_ProfilePart):
    language: str
    proficiency: str | None = None


class LocationPreferences(_ProfilePart):
    preferred_countries: CountryCodes = ()
    open_to_relocation: bool = False
    work_authorised_countries: CountryCodes = ()
    remote: RemotePreference = RemotePreference.ANYWHERE


class ProfileExtraction(_ProfilePart):
    """What the LLM reads from the Original CV: never the Location Preferences."""

    contact: Contact = Contact()
    title: str = Field(default="", max_length=MAX_TITLE_CHARACTERS)
    summary: str = ""
    seniority: Seniority | None = None
    years_of_experience: int | None = Field(default=None, ge=0, le=MAX_YEARS_OF_EXPERIENCE)
    skills: UniqueTexts = ()
    certifications: CleanTexts = ()
    experience: tuple[ExperienceEntry, ...] = ()
    education: tuple[EducationEntry, ...] = ()
    languages: tuple[LanguageSkill, ...] = ()


class ProfileDraft(ProfileExtraction):
    """A Profile the Candidate has not saved yet, still free to have no title."""

    location_preferences: LocationPreferences = LocationPreferences()


class Profile(ProfileDraft):
    """The Profile the Candidate saved."""

    title: str = Field(min_length=1, max_length=MAX_TITLE_CHARACTERS)
