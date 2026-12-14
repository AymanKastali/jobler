"""The database connection, and what every Postgres table shares.

The async engine and its sessions, the one MetaData the migrations read, and the UTC timestamp type.
"""

from datetime import UTC, datetime

import psycopg
from sqlalchemy import DateTime, Dialect, TypeDecorator
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

# The errors of a database that could not be reached or dropped the connection: worth retrying.
# SQLAlchemy wraps the driver's errors; the checkpointer uses psycopg directly, which raises them
# unwrapped.
STORE_UNREACHABLE_ERRORS: tuple[type[Exception], ...] = (
    OperationalError,
    InterfaceError,
    psycopg.OperationalError,
    psycopg.InterfaceError,
)

# Every SQLModel table joins this one MetaData, so the migrations see each of them.
TABLE_METADATA = SQLModel.metadata


def create_database_engine(database_url: str) -> AsyncEngine:
    """An async engine for the database at the URL (postgresql+psycopg://...)."""
    return create_async_engine(database_url)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """A session factory on the engine whose objects stay readable after their commit."""
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class UtcDateTime(TypeDecorator[datetime]):
    """A timestamptz column read back in UTC.

    Postgres returns timestamptz in the session's TimeZone, which the server, the role or the
    client (PGTZ) may set to anything; Jobler's dates are UTC everywhere.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:  # noqa: ARG002 - SQLAlchemy's signature
        if value is None:
            return None
        return value.astimezone(UTC)
