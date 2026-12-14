"""The ranking against the real embedder, cross-encoder and local Qwen: run with make test-local."""

from collections.abc import Callable
from datetime import UTC, datetime

import pytest

from jobler.contexts.candidate.profile import LocationPreferences, Profile, RemotePreference
from jobler.contexts.job_discovery.in_memory_job_store import InMemoryJobStore
from jobler.contexts.job_discovery.listing import Listing
from jobler.contexts.matching.cross_encoder_reranker import CrossEncoderReranker
from jobler.contexts.matching.judge import LlmJudge
from jobler.infrastructure.langchain_embedder import EmbedderConnection, LangChainEmbedder
from jobler.infrastructure.langchain_structured_llm import LangChainStructuredLlm, LlmConnection
from jobler.infrastructure.llm_cache import CachingStructuredLlm, InMemoryLlmCache
from jobler.settings import Settings
from jobler.workflows.ranking import RankingServices, rank_jobs

pytestmark = [pytest.mark.ollama, pytest.mark.models]

type MakeListing = Callable[..., Listing]

PROFILE = Profile(
    title="Senior Backend Engineer",
    seniority="senior",
    years_of_experience=8,
    skills=("Python", "FastAPI", "PostgreSQL", "Docker"),
    summary="Builds and runs Python APIs on PostgreSQL.",
    location_preferences=LocationPreferences(remote=RemotePreference.ANYWHERE),
)


def synthetic_listings(make_listing: MakeListing) -> list[Listing]:
    return [
        make_listing(
            source_job_id="fit",
            title="Senior Python Backend Engineer",
            company="Acme Analytics",
            location="Remote",
            description=(
                "<p>We need a senior backend engineer with 6+ years of experience to build Python "
                "APIs with FastAPI on PostgreSQL, shipped in Docker containers. Fully remote.</p>"
            ),
        ),
        make_listing(
            source_job_id="pastry",
            title="Pastry Chef",
            company="Le Croissant",
            location="Paris, France (on site)",
            description="<p>Bake croissants and tarts every morning in our Paris bakery.</p>",
        ),
        make_listing(
            source_job_id="intern",
            title="Backend Engineering Intern",
            company="Acme Analytics",
            location="Remote",
            description=(
                "<p>A summer internship for students: learn Python and help our backend team.</p>"
            ),
        ),
    ]


async def test_the_fit_job_ranks_first_and_scores_at_least_60(make_listing: MakeListing) -> None:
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
    embedder = LangChainEmbedder(
        EmbedderConnection(
            provider=settings.embedding_provider,
            model=settings.embedding_model,
            base_url=settings.embedding_base_url,
        )
    )
    structured_llm = CachingStructuredLlm(chat_model, InMemoryLlmCache(), settings.llm_model)
    services = RankingServices(
        embedder=embedder,
        reranker=CrossEncoderReranker(settings.reranker_model, settings.reranker_device),
        judge=LlmJudge(structured_llm),
        shortlist_size=settings.shortlist_size,
    )
    job_store = InMemoryJobStore()
    now = datetime.now(UTC)
    await job_store.save_listings(synthetic_listings(make_listing), now)

    ranked = await rank_jobs(PROFILE, job_store, services, lambda: now)
    await chat_model.aclose()
    await embedder.aclose()

    match_by_title = {each.stored_job.job.title: each.match for each in ranked}
    pastry_match = match_by_title["Pastry Chef"]
    assert ranked[0].stored_job.job.title == "Senior Python Backend Engineer"
    assert ranked[0].match is not None
    assert ranked[0].match.score >= 60
    assert pastry_match is None or pastry_match.score < 60
