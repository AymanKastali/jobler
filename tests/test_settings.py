"""Jobler's settings, read from the environment and never from the real .env in tests."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from jobler.settings import Settings

COMPOSE_DATABASE_URL = "postgresql+psycopg://jobler:jobler@localhost:5432/jobler"


def test_the_database_url_defaults_to_the_compose_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("JOBLER_DATABASE_URL", raising=False)

    settings = Settings(_env_file=None)

    assert settings.database_url == COMPOSE_DATABASE_URL


def test_the_database_url_is_read_from_jobler_database_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other_url = "postgresql+psycopg://someone:secret@db.internal:5432/jobs"
    monkeypatch.setenv("JOBLER_DATABASE_URL", other_url)

    settings = Settings(_env_file=None)

    assert settings.database_url == other_url


def test_the_data_directory_defaults_to_data(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JOBLER_DATA_DIR", raising=False)

    settings = Settings(_env_file=None)

    assert settings.data_dir == Path("data")


def test_docling_runs_on_the_cpu_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JOBLER_DOCLING_DEVICE", raising=False)

    settings = Settings(_env_file=None)

    assert settings.docling_device == "cpu"


def test_the_llm_defaults_to_the_local_ollama_qwen(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("PROVIDER", "MODEL", "BASE_URL", "CONTEXT_TOKENS", "TIMEOUT_SECONDS"):
        monkeypatch.delenv(f"JOBLER_LLM_{name}", raising=False)

    settings = Settings(_env_file=None)

    assert settings.llm_provider == "ollama"
    assert settings.llm_model == "qwen3.5:9b"
    assert settings.llm_base_url == "http://localhost:11434"
    assert settings.llm_context_tokens == 16384
    assert settings.llm_timeout_seconds == 300


def test_the_embedder_defaults_to_the_local_ollama_qwen(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("PROVIDER", "MODEL", "BASE_URL"):
        monkeypatch.delenv(f"JOBLER_EMBEDDING_{name}", raising=False)

    settings = Settings(_env_file=None)

    assert settings.embedding_provider == "ollama"
    assert settings.embedding_model == "qwen3-embedding:0.6b"
    assert settings.embedding_base_url == "http://localhost:11434"


def test_the_reranker_is_on_and_runs_on_the_cpu_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("ENABLED", "MODEL", "DEVICE"):
        monkeypatch.delenv(f"JOBLER_RERANKER_{name}", raising=False)

    settings = Settings(_env_file=None)

    assert settings.reranker_enabled is True
    assert settings.reranker_model == "BAAI/bge-reranker-v2-m3"
    assert settings.reranker_device == "cpu"


def test_the_shortlist_holds_40_jobs_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JOBLER_SHORTLIST_SIZE", raising=False)

    settings = Settings(_env_file=None)

    assert settings.shortlist_size == 40


@pytest.mark.parametrize("shortlist_size", ["0", "201"])
def test_a_shortlist_outside_1_to_200_is_refused(
    shortlist_size: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JOBLER_SHORTLIST_SIZE", shortlist_size)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)
