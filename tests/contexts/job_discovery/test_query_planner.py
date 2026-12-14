"""The LLM Query Planner asks the Structured LLM for a Query Plan, with every input as data."""

import json
from collections.abc import Mapping

from pydantic import BaseModel

from jobler.contexts.candidate.profile import Contact, Profile
from jobler.contexts.job_discovery.filters import Filters
from jobler.contexts.job_discovery.query_plan import QueryPlan
from jobler.contexts.job_discovery.query_planner import (
    BROADEN_QUERIES_PROMPT,
    PLAN_QUERIES_PROMPT,
    LlmQueryPlanner,
)
from jobler.infrastructure.structured_llm import Prompt

PROFILE = Profile(
    title="Backend Engineer",
    summary="Builds APIs.",
    skills=("Python", "FastAPI"),
    contact=Contact(name="Synthetic Person", email="person@example.com", location="Lisbon"),
)
PLAN = QueryPlan(titles=("Backend Engineer", "API Engineer"), keywords=("Python",))


class RecordingLlm:
    """A Structured LLM that records its calls and answers with a fixed Query Plan."""

    def __init__(self, answer: QueryPlan = PLAN) -> None:
        self.answer = answer
        self.calls: list[tuple[Prompt, Mapping[str, str]]] = []

    async def generate[T: BaseModel](
        self, prompt: Prompt, data: Mapping[str, str], schema: type[T]
    ) -> T:
        self.calls.append((prompt, data))
        return schema.model_validate(self.answer.model_dump())


async def test_planning_uses_plan_queries_v1_and_returns_the_plan() -> None:
    llm = RecordingLlm()

    plan = await LlmQueryPlanner(llm).plan(PROFILE, Filters())

    [(prompt, _data)] = llm.calls
    assert (prompt.name, prompt.version) == ("plan_queries", "v1")
    assert plan == PLAN


async def test_include_and_exclude_keywords_reach_the_prompt_as_data() -> None:
    llm = RecordingLlm()
    filters = Filters(include_keywords=("Kafka",), exclude_keywords=("PHP",))

    await LlmQueryPlanner(llm).plan(PROFILE, filters)

    [(prompt, data)] = llm.calls
    filters_block = json.loads(data["filters"])
    assert filters_block["include_keywords"] == ["Kafka"]
    assert filters_block["exclude_keywords"] == ["PHP"]
    assert "Kafka" not in prompt.text
    assert "PHP" not in prompt.text


async def test_the_profile_block_carries_no_contact_details() -> None:
    llm = RecordingLlm()

    await LlmQueryPlanner(llm).plan(PROFILE, Filters())

    profile_block = llm.calls[0][1]["profile"]
    assert "Synthetic Person" not in profile_block
    assert "person@example.com" not in profile_block
    assert json.loads(profile_block)["title"] == "Backend Engineer"


async def test_broadening_shows_every_tried_plan_and_the_strong_match_count() -> None:
    llm = RecordingLlm()
    tried_plans = [PLAN, QueryPlan(titles=("Python Developer",))]

    await LlmQueryPlanner(llm).broaden(PROFILE, Filters(), tried_plans, strong_match_count=3)

    [(prompt, data)] = llm.calls
    assert (prompt.name, prompt.version) == ("broaden_queries", "v1")
    assert json.loads(data["tried_plans"]) == [plan.model_dump(mode="json") for plan in tried_plans]
    assert data["strong_matches"] == "3"


def test_both_prompts_name_their_data_tags() -> None:
    assert PLAN_QUERIES_PROMPT.data_tags == ("profile", "filters")
    assert BROADEN_QUERIES_PROMPT.data_tags == (
        "profile",
        "filters",
        "tried_plans",
        "strong_matches",
    )
