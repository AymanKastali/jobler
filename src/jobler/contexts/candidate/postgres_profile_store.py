"""The Postgres Profile Store: the one Candidate's Profile as a JSONB document in one row."""

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, Column, Integer, func
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel import Field, SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from jobler.contexts.candidate.profile import Profile
from jobler.infrastructure.database import UtcDateTime

# Jobler has one Candidate per installation, so the Profile always lives in row 1.
_CANDIDATE_ROW_ID = 1


class PostgresProfileStore:
    """Keeps the Profile in Postgres; each call to a method is one transaction."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def load(self) -> Profile | None:
        saved_profile_query = select(_ProfileRow.document).where(
            _ProfileRow.id == _CANDIDATE_ROW_ID
        )
        async with self._session_factory() as session:
            result = await session.exec(saved_profile_query)
            document = result.one_or_none()
        if document is None:
            return None
        return Profile.model_validate(document)

    async def save(self, profile: Profile) -> None:
        document = profile.model_dump(mode="json")
        new_profile = insert(_ProfileRow).values(id=_CANDIDATE_ROW_ID, document=document)
        upsert = new_profile.on_conflict_do_update(
            index_elements=["id"],
            set_={"document": new_profile.excluded.document, "updated_at": func.now()},
        )
        async with self._session_factory() as session, session.begin():
            await session.exec(upsert)


class _ProfileRow(SQLModel, table=True):
    __tablename__ = "profiles"
    __table_args__ = (
        CheckConstraint(f"id = {_CANDIDATE_ROW_ID}", name="ck_profiles_single_candidate"),
    )

    id: int = Field(sa_column=Column(Integer, primary_key=True, autoincrement=False))
    document: Any = Field(sa_column=Column(JSONB, nullable=False))
    updated_at: datetime = Field(
        sa_column=Column(UtcDateTime, nullable=False, server_default=func.now())
    )
