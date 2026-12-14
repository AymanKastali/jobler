"""Jobler's settings, read from the environment and never from the real .env in tests."""

import pytest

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
