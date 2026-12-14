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
