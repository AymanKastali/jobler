"""The composition root: the real app serves every route and builds every service once."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import ClassVar

import pytest
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from jobler.contexts.candidate.docling_cv_converter import DoclingCvConverter
from jobler.contexts.candidate.original_cv_store import DirectoryOriginalCvStore
from jobler.contexts.candidate.postgres_profile_store import PostgresProfileStore
from jobler.contexts.candidate.profile_extractor import LlmProfileExtractor
from jobler.contexts.job_discovery.in_memory_search_store import InMemorySearchStore
from jobler.contexts.job_discovery.postgres_job_store import PostgresJobStore
from jobler.contexts.matching.caching_reranker import CachingReranker
from jobler.contexts.matching.cross_encoder_reranker import CrossEncoderReranker
from jobler.infrastructure.langgraph_runner import (
    LangGraphWorkflowRunner,
    in_memory_workflow_runner,
)
from jobler.infrastructure.workflow_runner import WorkflowDefinition
from jobler.interfaces.api import app as app_module
from jobler.interfaces.api.app import create_app
from jobler.interfaces.api.validation_errors import refuse_without_echoing_input
from jobler.settings import Settings
from jobler.workflows.search_events import SearchEventBroker
from jobler.workflows.search_graph import SearchState
from jobler.workflows.search_runner import BackgroundSearchRunner


def test_create_app_serves_the_search_jobs_and_profile_routes() -> None:
    app = create_app()

    served_paths = set(app.openapi()["paths"])

    assert served_paths == {
        "/searches",
        "/searches/{search_id}",
        "/searches/{search_id}/events",
        "/searches/{search_id}/resume",
        "/jobs",
        "/profile",
        "/profile/cv",
        "/health",
    }


def test_create_app_refuses_requests_without_echoing_what_was_sent() -> None:
    app = create_app()

    assert app.exception_handlers[RequestValidationError] is refuse_without_echoing_input


class RecordingSearchRunner(BackgroundSearchRunner):
    """The real runner, recording that the lifespan asked it to clean up and to shut down."""

    calls: ClassVar[list[str]] = []

    async def interrupt_orphans(self) -> None:
        self.calls.append("interrupt_orphans")
        await super().interrupt_orphans()

    async def shutdown(self) -> None:
        self.calls.append("shutdown")
        await super().shutdown()


@asynccontextmanager
async def in_memory_runner_for(
    definition: WorkflowDefinition[SearchState],
    database_url: str,  # noqa: ARG001 - postgres_workflow_runner's signature
) -> AsyncIterator[LangGraphWorkflowRunner[SearchState]]:
    yield in_memory_workflow_runner(definition)


def test_the_lifespan_builds_every_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Run from an empty directory, so the settings never read the real .env. The checkpointer and
    # the Search Store are the in-memory ones, so nothing connects: the engine connects on its
    # first query and Ollama on its first call. The reranker is off, so CI never downloads the
    # cross-encoder.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JOBLER_RERANKER_ENABLED", "false")
    monkeypatch.setattr(app_module, "postgres_workflow_runner", in_memory_runner_for)
    monkeypatch.setattr(app_module, "PostgresSearchStore", lambda _engine: InMemorySearchStore())
    monkeypatch.setattr(app_module, "BackgroundSearchRunner", RecordingSearchRunner)
    RecordingSearchRunner.calls.clear()
    app = create_app()

    with TestClient(app):
        state = app.state
        assert isinstance(state.job_store, PostgresJobStore)
        assert isinstance(state.cv_converter, DoclingCvConverter)
        assert isinstance(state.original_cv_store, DirectoryOriginalCvStore)
        assert isinstance(state.profile_extractor, LlmProfileExtractor)
        assert isinstance(state.profile_store, PostgresProfileStore)
        assert isinstance(state.search_runner, RecordingSearchRunner)
        assert isinstance(state.search_store, InMemorySearchStore)
        assert isinstance(state.search_event_broker, SearchEventBroker)
        assert state.strong_match_score == 60
        assert RecordingSearchRunner.calls == ["interrupt_orphans"]

    assert RecordingSearchRunner.calls == ["interrupt_orphans", "shutdown"]


def test_search_limits_and_ranking_services_come_from_the_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBLER_MAX_SEARCH_ATTEMPTS", "2")
    settings = Settings(_env_file=None)

    limits = app_module._search_limits(settings)  # noqa: SLF001

    assert limits.max_attempts == 2
    assert limits.max_queries_per_attempt == settings.max_queries_per_attempt


@pytest.mark.models
def test_an_enabled_reranker_is_the_cross_encoder_behind_a_score_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("JOBLER_RERANKER_ENABLED", raising=False)
    settings = Settings(_env_file=None)

    reranker = app_module._reranker(settings)  # noqa: SLF001

    assert isinstance(reranker, CachingReranker)
    assert isinstance(reranker._inner, CrossEncoderReranker)  # noqa: SLF001
