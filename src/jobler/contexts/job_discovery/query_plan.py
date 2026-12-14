"""The Query Plan: the titles and keywords one Search attempt fetches, and its Source queries.

The LLM plans; code builds the queries, so their number and shape never depend on the model.
"""

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field

from jobler.contexts.candidate.profile import Profile, UniqueTexts, unique_ignoring_case
from jobler.contexts.job_discovery.source_adapter import SourceQuery

# Each title is also sent with this many of the plan's first keywords.
TOP_KEYWORDS_PER_QUERY = 2


class QueryPlan(BaseModel):
    """The titles to search for, the Profile's own and related ones, and the key skills."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)

    titles: UniqueTexts = Field(min_length=1)
    keywords: UniqueTexts = ()


def build_queries(plan: QueryPlan, max_queries: int) -> tuple[SourceQuery, ...]:
    """Each title alone, then each title with the top keywords, without repeats, up to the cap."""
    top_keywords = plan.keywords[:TOP_KEYWORDS_PER_QUERY]
    title_queries = [SourceQuery((title,)) for title in plan.titles]
    title_and_keyword_queries = [SourceQuery((title, *top_keywords)) for title in plan.titles]
    every_query = dict.fromkeys([*title_queries, *title_and_keyword_queries])
    return tuple(every_query)[:max_queries]


def fallback_plan(profile: Profile) -> QueryPlan:
    """The plan when the planner's answer never fits: the Profile's title alone."""
    return QueryPlan(titles=(profile.title,))


def plan_terms(plans: Sequence[QueryPlan]) -> tuple[str, ...]:
    """Every title then keyword of every plan, in order, each once ignoring case."""
    every_term = (term for plan in plans for term in (*plan.titles, *plan.keywords))
    return unique_ignoring_case(every_term)
