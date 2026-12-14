"""Tests for the Query Plan and the Source queries built from it."""

import pytest
from pydantic import ValidationError

from jobler.contexts.candidate.profile import Profile
from jobler.contexts.job_discovery.query_plan import (
    QueryPlan,
    build_queries,
    fallback_plan,
    plan_terms,
)
from jobler.contexts.job_discovery.source_adapter import SourceQuery


def test_queries_put_every_title_first_then_titles_with_top_keywords() -> None:
    plan = QueryPlan(titles=("A", "B"), keywords=("x", "y", "z"))

    queries = build_queries(plan, max_queries=5)

    assert queries == (
        SourceQuery(("A",)),
        SourceQuery(("B",)),
        SourceQuery(("A", "x", "y")),
        SourceQuery(("B", "x", "y")),
    )


def test_queries_respect_the_cap() -> None:
    plan = QueryPlan(titles=("A", "B"), keywords=("x",))

    assert build_queries(plan, max_queries=1) == (SourceQuery(("A",)),)


def test_a_plan_without_keywords_queries_its_titles_once() -> None:
    plan = QueryPlan(titles=("A",))

    assert build_queries(plan, max_queries=5) == (SourceQuery(("A",)),)


def test_a_plan_needs_a_title() -> None:
    with pytest.raises(ValidationError):
        QueryPlan(titles=(), keywords=("x",))


def test_plan_terms_drop_repeats_ignoring_case() -> None:
    plans = [
        QueryPlan(titles=("Backend Engineer",), keywords=("Python",)),
        QueryPlan(titles=("backend engineer", "API Engineer"), keywords=("python", "Go")),
    ]

    assert plan_terms(plans) == ("Backend Engineer", "Python", "API Engineer", "Go")


def test_the_fallback_plan_is_the_profile_title() -> None:
    profile = Profile(title="Backend Engineer", skills=("Python",))

    assert fallback_plan(profile) == QueryPlan(titles=("Backend Engineer",))
