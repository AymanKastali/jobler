"""The Query Planner against the local Qwen: run with make test-local."""

import pytest

from jobler.contexts.candidate.profile import Profile, Seniority
from jobler.contexts.job_discovery.filters import Filters
from jobler.contexts.job_discovery.query_plan import build_queries
from jobler.contexts.job_discovery.query_planner import LlmQueryPlanner
from jobler.infrastructure.langchain_structured_llm import LangChainStructuredLlm, LlmConnection
from jobler.infrastructure.llm_cache import CachingStructuredLlm, InMemoryLlmCache
from jobler.settings import Settings

pytestmark = pytest.mark.ollama

PROFILE = Profile(
    title="Senior Backend Engineer",
    seniority=Seniority.SENIOR,
    years_of_experience=8,
    skills=("Python", "FastAPI", "PostgreSQL"),
    summary="Builds and runs Python APIs on PostgreSQL.",
)


async def test_the_real_planner_returns_a_valid_query_plan() -> None:
    settings = Settings(_env_file=None)
    chat_model = LangChainStructuredLlm(
        LlmConnection(
            provider=settings.llm_provider,
            model=settings.llm_model,
            base_url=settings.llm_base_url,
            context_tokens=settings.llm_context_tokens,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    )
    structured_llm = CachingStructuredLlm(chat_model, InMemoryLlmCache(), settings.llm_model)

    plan = await LlmQueryPlanner(structured_llm).plan(PROFILE, Filters())
    await chat_model.aclose()

    folded_titles = [title.casefold() for title in plan.titles]
    assert any("backend" in title or "python" in title for title in folded_titles)
    assert build_queries(plan, max_queries=5)
