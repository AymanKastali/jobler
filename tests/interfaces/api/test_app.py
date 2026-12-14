"""The composition root: the real app serves every route and builds every service once."""

from pathlib import Path

import pytest
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from jobler.contexts.candidate.docling_cv_converter import DoclingCvConverter
from jobler.contexts.candidate.original_cv_store import DirectoryOriginalCvStore
from jobler.contexts.candidate.postgres_profile_store import PostgresProfileStore
from jobler.contexts.candidate.profile_extractor import LlmProfileExtractor
from jobler.contexts.job_discovery.postgres_job_store import PostgresJobStore
from jobler.contexts.matching.caching_reranker import CachingReranker
from jobler.contexts.matching.cross_encoder_reranker import CrossEncoderReranker
from jobler.contexts.matching.judge import LlmJudge
from jobler.contexts.matching.reranker import OrderKeepingReranker
from jobler.infrastructure.langchain_embedder import LangChainEmbedder
from jobler.interfaces.api.app import create_app
from jobler.interfaces.api.validation_errors import refuse_without_echoing_input


def test_create_app_serves_the_search_jobs_and_profile_routes() -> None:
    app = create_app()

    served_paths = set(app.openapi()["paths"])

    assert served_paths == {"/searches", "/jobs", "/profile", "/profile/cv"}


def test_create_app_refuses_requests_without_echoing_what_was_sent() -> None:
    app = create_app()

    assert app.exception_handlers[RequestValidationError] is refuse_without_echoing_input


def test_the_lifespan_builds_every_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Run from an empty directory, so the settings never read the real .env. Nothing here
    # connects: the engine connects on its first query and Ollama on its first call. The reranker
    # is off, so CI never downloads the cross-encoder.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JOBLER_RERANKER_ENABLED", "false")
    monkeypatch.delenv("JOBLER_SHORTLIST_SIZE", raising=False)
    app = create_app()

    with TestClient(app):
        state = app.state
        assert isinstance(state.job_store, PostgresJobStore)
        assert isinstance(state.cv_converter, DoclingCvConverter)
        assert isinstance(state.original_cv_store, DirectoryOriginalCvStore)
        assert isinstance(state.profile_extractor, LlmProfileExtractor)
        assert isinstance(state.profile_store, PostgresProfileStore)
        ranking_services = state.ranking_services
        assert isinstance(ranking_services.embedder, LangChainEmbedder)
        assert isinstance(ranking_services.reranker, OrderKeepingReranker)
        assert isinstance(ranking_services.judge, LlmJudge)
        assert ranking_services.shortlist_size == 40


@pytest.mark.models
def test_an_enabled_reranker_is_the_cross_encoder_behind_a_score_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("JOBLER_RERANKER_ENABLED", raising=False)
    app = create_app()

    with TestClient(app):
        reranker = app.state.ranking_services.reranker
        assert isinstance(reranker, CachingReranker)
        assert isinstance(reranker._inner, CrossEncoderReranker)  # noqa: SLF001
