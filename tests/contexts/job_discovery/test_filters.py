"""Tests for the Filters a Search honours, Country Scope, and the rule retrieval applies."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from jobler.contexts.candidate.profile import LocationPreferences, RemotePreference
from jobler.contexts.job_discovery.filters import (
    Filters,
    MinimumSalary,
    RetrievalFilters,
    admitted_workplaces,
    contains_whole_word,
    country_scope,
    remote_excluded_by_profile,
    retrieval_filters,
    salary_unverified,
)
from jobler.contexts.job_discovery.job import Job
from jobler.contexts.job_discovery.listing import Listing, Salary, Workplace

type MakeListing = Callable[..., Listing]

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
EURO_FLOOR = MinimumSalary(amount=Decimal(60000), currency="EUR")


def job_of(make_listing: MakeListing, **overrides: object) -> Job:
    return Job((make_listing(**overrides),))


@pytest.fixture
def remote_unrestricted(make_listing: MakeListing) -> Job:
    return job_of(make_listing, source_job_id="remote-anywhere")


@pytest.fixture
def remote_in_germany(make_listing: MakeListing) -> Job:
    return job_of(make_listing, source_job_id="remote-de", countries=("DE",))


@pytest.fixture
def on_site_in_germany(make_listing: MakeListing) -> Job:
    return job_of(
        make_listing, source_job_id="on-site-de", countries=("DE",), workplace=Workplace.ON_SITE
    )


def test_an_empty_filters_body_is_valid() -> None:
    assert Filters.model_validate({}) == Filters()


@pytest.mark.parametrize(
    "body",
    [
        {"colour": "x"},
        {"posted_within_days": 0},
        {"posted_within_days": 366},
        {"min_match_score": 101},
        {"min_match_score": -1},
        {"min_salary": {"amount": 0, "currency": "EUR"}},
        {"min_salary": {"amount": 1, "currency": "EURO"}},
    ],
)
def test_filters_refuse_unknown_fields_and_out_of_range_values(body: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Filters.model_validate(body)


def test_a_lowercase_salary_currency_is_upper_cased() -> None:
    assert MinimumSalary(amount=Decimal(1), currency="eur").currency == "EUR"


def test_anywhere_covers_unrestricted_and_authorised_remote_jobs_but_not_on_site_abroad(
    remote_unrestricted: Job, remote_in_germany: Job, on_site_in_germany: Job
) -> None:
    preferences = LocationPreferences(
        preferred_countries=("FR",), work_authorised_countries=("DE",)
    )

    scope = country_scope(Filters(), preferences)

    assert scope.covers(remote_unrestricted)
    assert scope.covers(remote_in_germany)
    assert not scope.covers(on_site_in_germany)


def test_preferred_countries_only_covers_unrestricted_remote_jobs_only(
    remote_unrestricted: Job, remote_in_germany: Job, on_site_in_germany: Job
) -> None:
    preferences = LocationPreferences(
        preferred_countries=("FR",),
        work_authorised_countries=("DE",),
        remote=RemotePreference.PREFERRED_COUNTRIES_ONLY,
    )

    scope = country_scope(Filters(), preferences)

    assert scope.covers(remote_unrestricted)
    assert not scope.covers(remote_in_germany)
    assert not scope.covers(on_site_in_germany)


def test_not_wanted_covers_no_remote_job(remote_unrestricted: Job, remote_in_germany: Job) -> None:
    preferences = LocationPreferences(
        work_authorised_countries=("DE",), remote=RemotePreference.NOT_WANTED
    )

    scope = country_scope(Filters(), preferences)

    assert not scope.covers(remote_unrestricted)
    assert not scope.covers(remote_in_germany)


def test_a_remote_workplace_filter_overrides_not_wanted_with_the_anywhere_rule(
    remote_unrestricted: Job, remote_in_germany: Job
) -> None:
    preferences = LocationPreferences(
        work_authorised_countries=("DE",), remote=RemotePreference.NOT_WANTED
    )

    scope = country_scope(Filters(workplaces=(Workplace.REMOTE,)), preferences)

    assert scope.covers(remote_unrestricted)
    assert scope.covers(remote_in_germany)


def test_a_countries_filter_overrides_the_preferred_countries(on_site_in_germany: Job) -> None:
    preferences = LocationPreferences(preferred_countries=("FR",))

    scope = country_scope(Filters(countries=("DE",)), preferences)

    assert scope.covers(on_site_in_germany)


def test_with_no_countries_anywhere_no_on_site_or_hybrid_job_is_covered(
    make_listing: MakeListing, on_site_in_germany: Job
) -> None:
    hybrid_in_germany = job_of(make_listing, countries=("DE",), workplace=Workplace.HYBRID)

    scope = country_scope(Filters(), LocationPreferences())

    assert not scope.covers(on_site_in_germany)
    assert not scope.covers(hybrid_in_germany)


def test_a_remote_job_open_only_to_unknown_countries_is_covered_by_nothing(
    make_listing: MakeListing,
) -> None:
    unknown_countries_only = job_of(make_listing, is_restricted_to_unknown_countries=True)
    preferences = LocationPreferences(preferred_countries=("FR",))

    scope = country_scope(Filters(), preferences)

    assert not scope.covers(unknown_countries_only)


@pytest.mark.parametrize(
    ("remote_preference", "workplaces", "is_excluded"),
    [
        (RemotePreference.NOT_WANTED, (), True),
        (RemotePreference.NOT_WANTED, (Workplace.REMOTE,), False),
        (RemotePreference.ANYWHERE, (), False),
        (RemotePreference.PREFERRED_COUNTRIES_ONLY, (), False),
    ],
)
def test_remote_excluded_by_profile_only_for_not_wanted_without_a_remote_filter(
    remote_preference: RemotePreference,
    workplaces: tuple[Workplace, ...],
    is_excluded: bool,  # noqa: FBT001 - a parametrized expectation
) -> None:
    preferences = LocationPreferences(remote=remote_preference)

    excluded = remote_excluded_by_profile(Filters(workplaces=workplaces), preferences)

    assert excluded is is_excluded


def test_default_retrieval_filters_admit_an_unrestricted_remote_job(
    remote_unrestricted: Job, on_site_in_germany: Job
) -> None:
    filters = retrieval_filters(Filters(), LocationPreferences(), NOW)

    assert filters.admits(remote_unrestricted)
    assert not filters.admits(on_site_in_germany)


def test_retrieval_filters_without_a_country_scope_admit_any_job(on_site_in_germany: Job) -> None:
    assert RetrievalFilters().admits(on_site_in_germany)


def test_admits_honours_the_workplace_filter(
    make_listing: MakeListing, remote_unrestricted: Job
) -> None:
    hybrid = job_of(make_listing, workplace=Workplace.HYBRID)
    filters = RetrievalFilters(workplaces=frozenset({Workplace.REMOTE}))

    assert filters.admits(remote_unrestricted)
    assert not filters.admits(hybrid)


def test_admits_honours_posted_after(make_listing: MakeListing) -> None:
    recent = job_of(make_listing, posted_at=NOW - timedelta(days=2))
    old = job_of(make_listing, posted_at=NOW - timedelta(days=20))
    filters = retrieval_filters(Filters(posted_within_days=7), LocationPreferences(), NOW)

    assert filters.admits(recent)
    assert not filters.admits(old)


def test_admits_honours_the_source_filter_on_any_listing(make_listing: MakeListing) -> None:
    from_two_sources = Job((make_listing(source="himalayas"), make_listing(source="remotive")))
    from_himalayas = job_of(make_listing, source="himalayas")
    filters = RetrievalFilters(sources=frozenset({"remotive"}))

    assert filters.admits(from_two_sources)
    assert not filters.admits(from_himalayas)


def test_admits_honours_the_company_filter_ignoring_case(make_listing: MakeListing) -> None:
    filters = retrieval_filters(Filters(companies=("ACME",)), LocationPreferences(), NOW)

    assert filters.admits(job_of(make_listing, company="Acme"))
    assert not filters.admits(job_of(make_listing, company="Globex"))


def test_admits_needs_every_include_keyword_and_no_exclude_keyword(
    make_listing: MakeListing,
) -> None:
    filters = RetrievalFilters(include_keywords=("Python", "Go"), exclude_keywords=("PHP",))

    assert filters.admits(job_of(make_listing, description="Python and Go."))
    assert not filters.admits(job_of(make_listing, description="Python only."))
    assert not filters.admits(job_of(make_listing, description="Python, Go and PHP."))


@pytest.mark.parametrize(
    ("salary", "is_admitted"),
    [
        (Salary(Decimal(50000), Decimal(60000), "EUR", is_yearly=True), True),
        (Salary(Decimal(60000), None, "EUR", is_yearly=True), True),
        (Salary(Decimal(40000), Decimal(59999), "EUR", is_yearly=True), False),
        (Salary(None, Decimal(50000), "EUR", is_yearly=True), False),
        (None, True),
        (Salary(Decimal(10), None, "USD", is_yearly=True), True),
        (Salary(Decimal(10), None, "EUR", is_yearly=False), True),
    ],
)
def test_admits_honours_the_salary_floor_and_keeps_unverifiable_salaries(
    make_listing: MakeListing,
    salary: Salary | None,
    is_admitted: bool,  # noqa: FBT001 - a parametrized expectation
) -> None:
    filters = RetrievalFilters(min_salary=EURO_FLOOR)

    assert filters.admits(job_of(make_listing, salary=salary)) is is_admitted


@pytest.mark.parametrize(
    ("salary", "is_unverified"),
    [
        (None, True),
        (Salary(Decimal(70000), None, "USD", is_yearly=True), True),
        (Salary(Decimal(70), None, "EUR", is_yearly=False), True),
        (Salary(Decimal(70000), None, "EUR", is_yearly=True), False),
    ],
)
def test_salary_unverified_labels_a_job_the_floor_could_not_check(
    make_listing: MakeListing,
    salary: Salary | None,
    is_unverified: bool,  # noqa: FBT001 - a parametrized expectation
) -> None:
    job = job_of(make_listing, salary=salary)

    assert salary_unverified(job, EURO_FLOOR) is is_unverified
    assert salary_unverified(job, None) is False


@pytest.mark.parametrize(
    ("text", "keyword", "is_contained"),
    [
        ("we use C++ daily", "C++", True),
        ("C+++", "C++", False),
        ("Node.js, Go", "node.js", True),
        ("golang", "go", False),
        ("We write C#.", "c#", True),
    ],
)
def test_whole_word_keywords_with_symbols(
    text: str,
    keyword: str,
    is_contained: bool,  # noqa: FBT001 - a parametrized expectation
) -> None:
    assert contains_whole_word(text, keyword) is is_contained


@pytest.mark.parametrize(
    ("filters", "preferences", "admissible"),
    [
        (Filters(), LocationPreferences(), {Workplace.REMOTE}),
        (
            Filters(),
            LocationPreferences(preferred_countries=("DE",)),
            {Workplace.REMOTE, Workplace.HYBRID, Workplace.ON_SITE},
        ),
        (
            Filters(),
            LocationPreferences(preferred_countries=("DE",), remote=RemotePreference.NOT_WANTED),
            {Workplace.HYBRID, Workplace.ON_SITE},
        ),
        (
            Filters(workplaces=(Workplace.ON_SITE,)),
            LocationPreferences(remote=RemotePreference.NOT_WANTED),
            set(),
        ),
        (
            Filters(workplaces=(Workplace.REMOTE,)),
            LocationPreferences(remote=RemotePreference.NOT_WANTED),
            {Workplace.REMOTE},
        ),
    ],
    ids=[
        "no countries: remote only",
        "a country in scope: all",
        "no remote work wanted",
        "on-site with no country: none",
        "an explicit remote filter overrides the profile",
    ],
)
def test_admitted_workplaces_follow_the_workplace_filter_and_country_scope(
    filters: Filters, preferences: LocationPreferences, admissible: set[Workplace]
) -> None:
    assert admitted_workplaces(filters, preferences) == admissible
