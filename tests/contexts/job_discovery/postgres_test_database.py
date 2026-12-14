"""The Postgres test database: refused unless named for tests, then migrated to the latest."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

TEST_DATABASE_URL_VARIABLE = "JOBLER_TEST_DATABASE_URL"
TEST_DATABASE_SUFFIX = "_test"
ALEMBIC_INI = Path(__file__).parents[3] / "alembic.ini"


def require_test_database(url: str) -> str:
    """Return the URL, or raise ValueError if it names a database not made for tests.

    The tests empty the tables, so they must never run against the Candidate's own database.
    """
    database_name = make_url(url).database or ""
    if not database_name.endswith(TEST_DATABASE_SUFFIX):
        message = f"the Postgres tests need a database whose name ends in {TEST_DATABASE_SUFFIX}"
        raise ValueError(message)
    return url


def apply_migrations(url: str) -> None:
    """Bring the database at the URL to the latest migration, as `make migrate` does."""
    alembic_config = Config(ALEMBIC_INI)
    alembic_config.set_main_option("sqlalchemy.url", url)
    command.upgrade(alembic_config, "head")
