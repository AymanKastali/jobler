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
    # connects: the engine connects on its first query and Ollama on its first call.
    monkeypatch.chdir(tmp_path)
    app = create_app()

    with TestClient(app):
        state = app.state
        assert isinstance(state.job_store, PostgresJobStore)
        assert isinstance(state.cv_converter, DoclingCvConverter)
        assert isinstance(state.original_cv_store, DirectoryOriginalCvStore)
        assert isinstance(state.profile_extractor, LlmProfileExtractor)
        assert isinstance(state.profile_store, PostgresProfileStore)
