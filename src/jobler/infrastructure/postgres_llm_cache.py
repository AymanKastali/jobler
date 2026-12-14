"""The LLM Cache in Postgres: one row per question, its answer kept as JSONB."""

import json
from dataclasses import asdict, fields
from datetime import datetime
from typing import Any

from sqlalchemy import Column, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel import Field, SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from jobler.infrastructure.database import UtcDateTime
from jobler.infrastructure.llm_cache import LlmCacheKey

_SHA256_HEX_LENGTH = 64
# The row's key columns are named after LlmCacheKey's fields, so the two cannot drift apart.
_KEY_COLUMNS = tuple(key_field.name for key_field in fields(LlmCacheKey))


class PostgresLlmCache:
    """Keeps LLM answers in Postgres; each call to a method is one transaction."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get(self, key: LlmCacheKey) -> str | None:
        # JSONB comes back parsed and may reorder keys, so the text is written out again here.
        answer_for_key = select(_LlmCacheRow.answer).filter_by(**asdict(key))
        async with self._session_factory() as session:
            result = await session.exec(answer_for_key)
            answer = result.one_or_none()
        if answer is None:
            return None
        return json.dumps(answer)

    async def put(self, key: LlmCacheKey, answer_json: str) -> None:
        new_answer = insert(_LlmCacheRow).values(**asdict(key), answer=json.loads(answer_json))
        upsert = new_answer.on_conflict_do_update(
            index_elements=_KEY_COLUMNS, set_={"answer": new_answer.excluded.answer}
        )
        async with self._session_factory() as session, session.begin():
            await session.exec(upsert)


class _LlmCacheRow(SQLModel, table=True):
    __tablename__ = "llm_cache"

    model: str = Field(sa_column=Column(Text, primary_key=True))
    prompt_name: str = Field(sa_column=Column(Text, primary_key=True))
    prompt_version: str = Field(sa_column=Column(Text, primary_key=True))
    input_sha256: str = Field(sa_column=Column(String(_SHA256_HEX_LENGTH), primary_key=True))
    answer: Any = Field(sa_column=Column(JSONB, nullable=False))
    created_at: datetime = Field(
        sa_column=Column(UtcDateTime, nullable=False, server_default=func.now())
    )
