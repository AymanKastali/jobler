"""The Query Planner: turns the Profile and the Filters into a Query Plan, and broadens one.

Every input reaches the model as a delimited data block, so the Candidate's keywords are never read
as instructions.
"""

import json
from collections.abc import Sequence
from typing import Protocol

from jobler.contexts.candidate.profile import Profile
from jobler.contexts.job_discovery.filters import Filters
from jobler.contexts.job_discovery.query_plan import QueryPlan
from jobler.infrastructure.structured_llm import StructuredLlm, load_prompt

PLAN_QUERIES_PROMPT = load_prompt(
    "jobler.contexts.job_discovery", "plan_queries", "v1", data_tags=("profile", "filters")
)
BROADEN_QUERIES_PROMPT = load_prompt(
    "jobler.contexts.job_discovery",
    "broaden_queries",
    "v1",
    data_tags=("profile", "filters", "tried_plans", "strong_matches"),
)

# What the planner reads of the Profile: enough to name related titles, no contact details.
_PLANNED_PROFILE_FIELDS = frozenset(
    {"title", "seniority", "years_of_experience", "skills", "summary"}
)
# What the planner reads of the Filters: the terms the Candidate insists on or avoids.
_PLANNED_FILTER_FIELDS = frozenset({"include_keywords", "exclude_keywords"})


class QueryPlanner(Protocol):
    """Plans the titles and keywords of a Search attempt."""

    async def plan(self, profile: Profile, filters: Filters) -> QueryPlan:
        """The first attempt's Query Plan."""
        ...

    async def broaden(
        self,
        profile: Profile,
        filters: Filters,
        tried_plans: Sequence[QueryPlan],
        strong_match_count: int,
    ) -> QueryPlan:
        """A wider Query Plan, unlike the ones already tried."""
        ...


class LlmQueryPlanner:
    """Plans with the Structured LLM and the v1 planning and Broadening prompts."""

    def __init__(self, structured_llm: StructuredLlm) -> None:
        self._structured_llm = structured_llm

    async def plan(self, profile: Profile, filters: Filters) -> QueryPlan:
        data_blocks = {
            "profile": planned_profile_json(profile),
            "filters": _planned_filters_json(filters),
        }
        return await self._structured_llm.generate(PLAN_QUERIES_PROMPT, data_blocks, QueryPlan)

    async def broaden(
        self,
        profile: Profile,
        filters: Filters,
        tried_plans: Sequence[QueryPlan],
        strong_match_count: int,
    ) -> QueryPlan:
        tried_plans_json = json.dumps([plan.model_dump(mode="json") for plan in tried_plans])
        data_blocks = {
            "profile": planned_profile_json(profile),
            "filters": _planned_filters_json(filters),
            "tried_plans": tried_plans_json,
            "strong_matches": str(strong_match_count),
        }
        return await self._structured_llm.generate(BROADEN_QUERIES_PROMPT, data_blocks, QueryPlan)


def planned_profile_json(profile: Profile) -> str:
    """The Profile the planner reads: title, seniority, experience, skills and summary only."""
    return profile.model_dump_json(include=set(_PLANNED_PROFILE_FIELDS))


def _planned_filters_json(filters: Filters) -> str:
    return filters.model_dump_json(include=set(_PLANNED_FILTER_FIELDS))
