"""The database connection: the async engine and the sessions the Postgres store works in."""

from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession


def create_database_engine(database_url: str) -> AsyncEngine:
    """An async engine for the database at the URL (postgresql+psycopg://...)."""
    return create_async_engine(database_url)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """A session factory on the engine whose objects stay readable after their commit."""
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
