"""The migrations run both ways, so a release can be rolled back."""

import pytest
from alembic import command
from postgres_test_database import alembic_config
from sqlalchemy import create_engine, inspect

pytestmark = pytest.mark.postgres


def table_exists(database_url: str, table_name: str) -> bool:
    engine = create_engine(database_url)
    try:
        return inspect(engine).has_table(table_name)
    finally:
        engine.dispose()


def test_the_latest_migration_downgrades_and_upgrades_cleanly(test_database_url: str) -> None:
    config = alembic_config(test_database_url)

    command.downgrade(config, "0001")
    assert not table_exists(test_database_url, "profiles")
    command.upgrade(config, "head")
    assert table_exists(test_database_url, "profiles")
    assert table_exists(test_database_url, "llm_cache")


def column_names(database_url: str, table_name: str) -> set[str]:
    engine = create_engine(database_url)
    try:
        return {column["name"] for column in inspect(engine).get_columns(table_name)}
    finally:
        engine.dispose()


def test_the_retrieval_columns_come_and_go_with_their_migration(test_database_url: str) -> None:
    config = alembic_config(test_database_url)

    command.downgrade(config, "0002")
    assert "embedding" not in column_names(test_database_url, "jobs")
    assert "search_vector" not in column_names(test_database_url, "listings")
    command.upgrade(config, "head")
    assert "embedding" in column_names(test_database_url, "jobs")
    assert "search_vector" in column_names(test_database_url, "listings")
