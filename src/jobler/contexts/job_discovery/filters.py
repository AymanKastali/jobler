"""The Filters a Candidate sets on a Search, Country Scope, and the rule retrieval applies.

Filters are what the Candidate asked for. RetrievalFilters are those Filters resolved against the
Profile's Location Preferences and the current time, ready for a Job Store to apply.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from jobler.contexts.candidate.profile import (
    CountryCodes,
    LocationPreferences,
    RemotePreference,
    UniqueTexts,
)
from jobler.contexts.job_discovery.job import Job
from jobler.contexts.job_discovery.listing import Salary, Workplace, is_currency_code
from jobler.contexts.job_discovery.source_adapter import source_key
from jobler.contexts.matching.match import MAX_MATCH_SCORE, MIN_MATCH_SCORE

MIN_POSTED_WITHIN_DAYS = 1
MAX_POSTED_WITHIN_DAYS = 365

# Symbols that end technology names (C++, C#, F#), so they belong to the word for keyword matching.
WORD_SYMBOLS = "+#"


def _as_currency_code(text: str) -> str:
    currency = text.strip().upper()
    if not is_currency_code(currency):
        message = "a currency must be a three-letter ISO 4217 code"
        raise ValueError(message)
    return currency


type CurrencyCode = Annotated[str, AfterValidator(_as_currency_code)]


class MinimumSalary(BaseModel):
    """A yearly salary floor in one currency."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    amount: Decimal = Field(gt=0)
    currency: CurrencyCode


class Filters(BaseModel):
    """The Candidate's constraints on a Search; an absent Filter constrains nothing."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    countries: CountryCodes = ()
    workplaces: tuple[Workplace, ...] = ()
    posted_within_days: int | None = Field(
        default=None, ge=MIN_POSTED_WITHIN_DAYS, le=MAX_POSTED_WITHIN_DAYS
    )
    sources: UniqueTexts = ()
    companies: UniqueTexts = ()
    min_salary: MinimumSalary | None = None
    include_keywords: UniqueTexts = ()
    exclude_keywords: UniqueTexts = ()
    min_match_score: int | None = Field(default=None, ge=MIN_MATCH_SCORE, le=MAX_MATCH_SCORE)

    @property
    def source_keys(self) -> frozenset[str]:
        """The Source Filter's names, as Source names are compared."""
        return frozenset(source_key(source) for source in self.sources)

    @property
    def wanted_workplaces(self) -> frozenset[Workplace]:
        """The workplaces the workplace Filter names; every workplace when it names none."""
        names_no_workplace = not self.workplaces
        if names_no_workplace:
            return frozenset(Workplace)
        return frozenset(self.workplaces)


@dataclass(frozen=True)
class CountryScope:
    """The countries a Search covers, for on-site and hybrid Jobs and for remote Jobs."""

    countries: frozenset[str]  # Where an on-site or hybrid Job must be.
    remote_allowed: bool
    remote_countries: frozenset[str]  # Where a country-restricted remote Job must be open.

    def covers(self, job: Job) -> bool:
        """Whether the Job is in scope."""
        job_countries = set(job.countries)
        if job.workplace is not Workplace.REMOTE:
            return bool(job_countries & self.countries)
        if not self.remote_allowed:
            return False
        is_open_everywhere = not job_countries and not job.is_restricted_to_unknown_countries
        is_open_to_a_remote_country = bool(job_countries & self.remote_countries)
        return is_open_everywhere or is_open_to_a_remote_country


def country_scope(filters: Filters, preferences: LocationPreferences) -> CountryScope:
    """The countries Filter if set, else the preferred countries, plus remote Jobs as allowed.

    An explicit remote workplace Filter overrides a Profile that wants no remote work, and then
    the anywhere rule applies.
    """
    in_scope = frozenset(filters.countries or preferences.preferred_countries)
    remote_preference = _effective_remote_preference(filters, preferences)
    if remote_preference is RemotePreference.NOT_WANTED:
        return CountryScope(countries=in_scope, remote_allowed=False, remote_countries=frozenset())
    if remote_preference is RemotePreference.PREFERRED_COUNTRIES_ONLY:
        return CountryScope(countries=in_scope, remote_allowed=True, remote_countries=in_scope)
    authorised_countries = frozenset(preferences.work_authorised_countries)
    return CountryScope(
        countries=in_scope, remote_allowed=True, remote_countries=in_scope | authorised_countries
    )


def admitted_workplaces(filters: Filters, preferences: LocationPreferences) -> frozenset[Workplace]:
    """The workplaces a Job may have and still pass the workplace Filter and Country Scope.

    A remote Job needs remote work allowed; an on-site or hybrid Job needs a country in scope.
    """
    scope = country_scope(filters, preferences)
    has_countries_in_scope = bool(scope.countries)
    admitted = set()
    for workplace in filters.wanted_workplaces:
        is_remote = workplace is Workplace.REMOTE
        is_admitted = scope.remote_allowed if is_remote else has_countries_in_scope
        if is_admitted:
            admitted.add(workplace)
    return frozenset(admitted)


def remote_excluded_by_profile(filters: Filters, preferences: LocationPreferences) -> bool:
    """Whether the Profile's remote preference alone keeps every remote Job out of the Search."""
    remote_preference = _effective_remote_preference(filters, preferences)
    return remote_preference is RemotePreference.NOT_WANTED


def _effective_remote_preference(
    filters: Filters, preferences: LocationPreferences
) -> RemotePreference:
    asks_for_remote_work = Workplace.REMOTE in filters.workplaces
    overrides_not_wanted = (
        preferences.remote is RemotePreference.NOT_WANTED and asks_for_remote_work
    )
    if overrides_not_wanted:
        return RemotePreference.ANYWHERE
    return preferences.remote


@dataclass(frozen=True)
class RetrievalFilters:
    """The Filters as a Job Store applies them in Hybrid Retrieval; each default admits all."""

    country_scope: CountryScope | None = None
    workplaces: frozenset[Workplace] = frozenset()
    posted_after: datetime | None = None
    sources: frozenset[str] = frozenset()  # Casefolded.
    companies: frozenset[str] = frozenset()  # Casefolded.
    min_salary: MinimumSalary | None = None
    include_keywords: tuple[str, ...] = field(default=())
    exclude_keywords: tuple[str, ...] = field(default=())

    def admits(self, job: Job) -> bool:
        """Whether the Job passes every Filter; the Postgres store's SQL mirrors this rule."""
        return (
            self._admits_location(job)
            and self._admits_posting(job)
            and _passes_salary_floor(job, self.min_salary)
            and self._admits_keywords(job)
        )

    def _admits_location(self, job: Job) -> bool:
        is_in_country_scope = self.country_scope is None or self.country_scope.covers(job)
        has_wanted_workplace = not self.workplaces or job.workplace in self.workplaces
        return is_in_country_scope and has_wanted_workplace

    def _admits_posting(self, job: Job) -> bool:
        is_recent_enough = self.posted_after is None or job.posted_at >= self.posted_after
        job_sources = {source_key(attribution.source) for attribution in job.attributions}
        is_from_wanted_source = not self.sources or bool(job_sources & self.sources)
        is_at_wanted_company = not self.companies or job.company.casefold() in self.companies
        return is_recent_enough and is_from_wanted_source and is_at_wanted_company

    def _admits_keywords(self, job: Job) -> bool:
        keyword_text = job.keyword_text
        has_every_include = all(
            contains_whole_word(keyword_text, keyword) for keyword in self.include_keywords
        )
        has_any_exclude = any(
            contains_whole_word(keyword_text, keyword) for keyword in self.exclude_keywords
        )
        return has_every_include and not has_any_exclude


def retrieval_filters(
    filters: Filters, preferences: LocationPreferences, now: datetime
) -> RetrievalFilters:
    """The Filters resolved against the Location Preferences and the current time."""
    posted_after = None
    if filters.posted_within_days is not None:
        posted_after = now - timedelta(days=filters.posted_within_days)
    return RetrievalFilters(
        country_scope=country_scope(filters, preferences),
        workplaces=frozenset(filters.workplaces),
        posted_after=posted_after,
        sources=filters.source_keys,
        companies=frozenset(company.casefold() for company in filters.companies),
        min_salary=filters.min_salary,
        include_keywords=filters.include_keywords,
        exclude_keywords=filters.exclude_keywords,
    )


def salary_unverified(job: Job, min_salary: MinimumSalary | None) -> bool:
    """Whether a salary floor was set and the Job's salary could not be checked against it.

    A Job with no salary, another currency or a non-yearly salary passes the floor unchecked.
    """
    if min_salary is None:
        return False
    return _comparable_salary(job.salary, min_salary) is None


def _passes_salary_floor(job: Job, min_salary: MinimumSalary | None) -> bool:
    """A comparable salary passes when its highest stated amount reaches the floor.

    A salary that cannot be compared passes: a Job the Source did not describe is not "below".
    """
    if min_salary is None:
        return True
    comparable_salary = _comparable_salary(job.salary, min_salary)
    if comparable_salary is None:
        return True
    return comparable_salary.highest_amount >= min_salary.amount


def _comparable_salary(salary: Salary | None, min_salary: MinimumSalary) -> Salary | None:
    """The salary, when it is yearly and in the floor's currency; otherwise None."""
    if salary is None:
        return None
    is_in_floor_currency = salary.currency == min_salary.currency
    is_comparable = is_in_floor_currency and salary.is_yearly
    if not is_comparable:
        return None
    return salary


def contains_whole_word(text: str, keyword: str) -> bool:
    """Whether the keyword appears in the text as a whole word, ignoring case.

    A word boundary is any character that is neither a word character nor a WORD_SYMBOLS one, so
    "C++" is found in "C++ and Go" but not in "C+++", and "go" is not found in "golang".
    """
    word_character = rf"[\w{re.escape(WORD_SYMBOLS)}]"
    whole_word = rf"(?<!{word_character}){re.escape(keyword)}(?!{word_character})"
    return re.search(whole_word, text, re.IGNORECASE) is not None
