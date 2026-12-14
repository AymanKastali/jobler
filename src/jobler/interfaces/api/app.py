"""The composition root: the one module that builds the concrete services Jobler runs on."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from jobler.contexts.candidate.docling_cv_converter import DoclingCvConverter
from jobler.contexts.candidate.original_cv_store import DirectoryOriginalCvStore
from jobler.contexts.candidate.postgres_profile_store import PostgresProfileStore
from jobler.contexts.candidate.profile_extractor import LlmProfileExtractor
from jobler.contexts.job_discovery.postgres_job_store import PostgresJobStore
from jobler.contexts.job_discovery.sources.himalayas import HIMALAYAS_TERMS, HimalayasAdapter
from jobler.contexts.matching.caching_reranker import CachingReranker
from jobler.contexts.matching.cross_encoder_reranker import CrossEncoderReranker
from jobler.contexts.matching.judge import LlmJudge
from jobler.contexts.matching.reranker import OrderKeepingReranker, Reranker
from jobler.infrastructure.database import create_database_engine, create_session_factory
from jobler.infrastructure.http_client import PacedHttpClient
from jobler.infrastructure.langchain_embedder import EmbedderConnection, LangChainEmbedder
from jobler.infrastructure.langchain_structured_llm import LangChainStructuredLlm, LlmConnection
from jobler.infrastructure.llm_cache import CachingStructuredLlm
from jobler.infrastructure.postgres_llm_cache import PostgresLlmCache
from jobler.interfaces.api.profile_routes import profile_router
from jobler.interfaces.api.routes import router
from jobler.interfaces.api.validation_errors import refuse_without_echoing_input
from jobler.settings import Settings
from jobler.workflows.ranking import RankingServices


def create_app() -> FastAPI:
    """The Jobler API, serving Searches, Jobs and the Profile."""
    app = FastAPI(title="Jobler", lifespan=_build_services)
    app.add_exception_handler(RequestValidationError, refuse_without_echoing_input)
    app.include_router(router)
    app.include_router(profile_router)
    return app


@asynccontextmanager
async def _build_services(app: FastAPI) -> AsyncGenerator[None]:
    # Built once per process: one paced client per Source keeps its pace across requests, and
    # Docling and the models are built once rather than per request. The cross-encoder loads here,
    # so a failed download stops startup, never a Search.
    settings = Settings()
    engine = create_database_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    himalayas_client = PacedHttpClient(HIMALAYAS_TERMS.max_requests_per_minute)
    app.state.source_adapters = (HimalayasAdapter(himalayas_client),)
    app.state.job_store = PostgresJobStore(session_factory)
    app.state.cv_converter = DoclingCvConverter(settings.docling_device)
    app.state.original_cv_store = DirectoryOriginalCvStore(settings.data_dir)
    structured_llm = LangChainStructuredLlm(_llm_connection(settings))
    llm_cache = PostgresLlmCache(session_factory)
    caching_structured_llm = CachingStructuredLlm(structured_llm, llm_cache, settings.llm_model)
    app.state.profile_extractor = LlmProfileExtractor(caching_structured_llm)
    app.state.profile_store = PostgresProfileStore(session_factory)
    embedder = LangChainEmbedder(_embedder_connection(settings))
    app.state.ranking_services = RankingServices(
        embedder=embedder,
        reranker=_reranker(settings),
        judge=LlmJudge(caching_structured_llm),
        shortlist_size=settings.shortlist_size,
    )
    yield
    await embedder.aclose()
    await structured_llm.aclose()
    await engine.dispose()


def _llm_connection(settings: Settings) -> LlmConnection:
    return LlmConnection(
        provider=settings.llm_provider,
        model=settings.llm_model,
        base_url=settings.llm_base_url,
        context_tokens=settings.llm_context_tokens,
        timeout_seconds=settings.llm_timeout_seconds,
    )


def _embedder_connection(settings: Settings) -> EmbedderConnection:
    return EmbedderConnection(
        provider=settings.embedding_provider,
        model=settings.embedding_model,
        base_url=settings.embedding_base_url,
    )


def _reranker(settings: Settings) -> Reranker:
    """The cross-encoder behind a score cache, or, when it is off, one that keeps retrieval's order.

    The cache spares a repeated Search the cross-encoder's minutes on CPU.
    """
    if not settings.reranker_enabled:
        return OrderKeepingReranker()
    cross_encoder = CrossEncoderReranker(settings.reranker_model, settings.reranker_device)
    return CachingReranker(cross_encoder)
