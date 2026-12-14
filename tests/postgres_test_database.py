"""The Postgres test database: refused unless named for tests, then migrated to the latest."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel.ext.asyncio.session import AsyncSession

from jobler.infrastructure.database import create_database_engine, create_session_factory

TEST_DATABASE_URL_VARIABLE = "JOBLER_TEST_DATABASE_URL"
TEST_DATABASE_SUFFIX = "_test"
ALEMBIC_INI = Path(__file__).parents[1] / "alembic.ini"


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
    command.upgrade(alembic_config(url), "head")


def alembic_config(url: str) -> Config:
    """Jobler's Alembic configuration, pointed at the database at the URL."""
    config = Config(ALEMBIC_INI)
    config.set_main_option("sqlalchemy.url", url)
    return config


@asynccontextmanager
async def session_factory_on_empty_tables(
    url: str, tables: str
) -> AsyncGenerator[async_sessionmaker[AsyncSession]]:
    """Sessions on the test database, after the comma-separated tables are emptied."""
    engine = create_database_engine(url)
    async with engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    yield create_session_factory(engine)
    await engine.dispose()
