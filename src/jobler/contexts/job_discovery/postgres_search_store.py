"""The Postgres Search Store: Searches and their Matches in two tables, translated here.

Nothing outside this module sees a row type. The run lock is a Postgres advisory lock held on its
own connection, so it holds across processes and frees itself if the holder dies.
"""

import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, Column, ForeignKey, Identity, Index, Integer, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, Insert, insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from sqlmodel import Field, SQLModel, col, select, update
from sqlmodel.ext.asyncio.session import AsyncSession

from jobler.contexts.job_discovery.filters import Filters
from jobler.contexts.job_discovery.search_store import (
    InterruptionReason,
    PlannedAttempt,
    SearchAlreadyRunning,
    SearchAttempt,
    SearchLocked,
    SearchMatch,
    SearchStatus,
    SearchSummary,
    StoredSearch,
)
from jobler.contexts.matching.match import Match
from jobler.infrastructure.database import (
    STORE_UNREACHABLE_ERRORS,
    UtcDateTime,
    create_session_factory,
)

# The first key of every Search's advisory lock. The value is arbitrary; it only has to differ
# from every other advisory lock namespace Jobler uses, and this is the only one so far.
_SEARCH_RUN_LOCK_NAMESPACE = 4
_ONE_RUNNING_SEARCH_INDEX = "uq_searches_one_running"

_TRY_RUN_LOCK = text("SELECT pg_try_advisory_lock(:namespace, :search_id)")
_RELEASE_RUN_LOCK = text("SELECT pg_advisory_unlock(:namespace, :search_id)")

# The order of matches(), best first and unscored last; rank_matches numbers Matches in it.
_MATCH_ORDER = "score DESC NULLS LAST, rank, job_id"

_MATCHES_BEST_FIRST = text(
    f"""
    SELECT job_id, score, reasons
    FROM search_matches
    WHERE search_id = :search_id
    ORDER BY {_MATCH_ORDER}
"""  # noqa: S608  # nosec B608 - the ORDER BY is a constant, never input
)

_RANK_MATCHES = text(
    f"""
    UPDATE search_matches
    SET rank = ordered.position
    FROM (
        SELECT job_id, row_number() OVER (ORDER BY {_MATCH_ORDER}) AS position
        FROM search_matches
        WHERE search_id = :search_id
    ) AS ordered
    WHERE search_matches.search_id = :search_id AND search_matches.job_id = ordered.job_id
"""  # noqa: S608  # nosec B608 - the ORDER BY is a constant, never input
)

_logger = logging.getLogger(__name__)


class PostgresSearchStore:
    """Keeps Searches in Postgres; each call to a method is one transaction."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine
        self._session_factory = create_session_factory(engine)

    @asynccontextmanager
    async def create_holding_run_lock(
        self, filters: Filters, *, remote_excluded_by_profile: bool, started_at: datetime
    ) -> AsyncGenerator[int]:
        new_search = insert(_SearchRow).values(
            status=SearchStatus.RUNNING.value,
            filters=filters.model_dump(mode="json"),
            attempts=[],
            failed_sources={},
            shortlist=[],
            remote_excluded_by_profile=remote_excluded_by_profile,
            started_at=started_at,
        )

        async def insert_and_lock(connection: AsyncConnection) -> int:
            return await self._insert_and_lock(connection, new_search)

        async with self._holding_run_lock(insert_and_lock) as search_id:
            yield search_id

    async def _insert_and_lock(self, connection: AsyncConnection, new_search: Insert) -> int:
        """Insert the Search and take its lock in one transaction, so the row becomes visible
        only once its lock is already held."""
        try:
            async with connection.begin():
                result = await connection.execute(new_search.returning(col(_SearchRow.id)))
                search_id = result.scalar_one()
                await _take_run_lock(connection, search_id)
        except IntegrityError as error:
            raise await self._already_running_from(error) from error
        return search_id

    async def _already_running_from(self, error: IntegrityError) -> SearchAlreadyRunning:
        """The refusal a breach of the one-running-Search index means; any other error re-raised."""
        is_another_search_running = _ONE_RUNNING_SEARCH_INDEX in str(error.orig)
        if not is_another_search_running:
            raise error
        running_id = await self.running_search_id()
        return SearchAlreadyRunning(running_id)

    async def get(self, search_id: int) -> StoredSearch | None:
        async with self._session_factory() as session:
            row = await session.get(_SearchRow, search_id)
        if row is None:
            return None
        return _stored_search_from(row)

    async def list_searches(self, strong_match_score: int) -> tuple[SearchSummary, ...]:
        strong_match_counts = (
            select(_SearchMatchRow.search_id, func.count().label("strong_match_count"))
            .where(col(_SearchMatchRow.score) >= strong_match_score)
            .group_by(col(_SearchMatchRow.search_id))
            .subquery()
        )
        newest_first = (
            select(_SearchRow, strong_match_counts.c.strong_match_count)
            .outerjoin(strong_match_counts, strong_match_counts.c.search_id == _SearchRow.id)
            .order_by(col(_SearchRow.started_at).desc(), col(_SearchRow.id).desc())
        )
        async with self._session_factory() as session:
            result = await session.exec(newest_first)
            rows = result.all()
        return tuple(
            SearchSummary(search=_stored_search_from(row), strong_match_count=count or 0)
            for row, count in rows
        )

    async def running_search_id(self) -> int | None:
        running = select(_SearchRow.id).where(_SearchRow.status == SearchStatus.RUNNING.value)
        async with self._session_factory() as session:
            result = await session.exec(running)
            return result.first()

    async def record_attempt(
        self, search_id: int, attempt_number: int, attempt: PlannedAttempt
    ) -> None:
        planned_attempt = attempt.model_dump(mode="json", include=set(PlannedAttempt.model_fields))
        async with self._session_factory() as session, session.begin():
            row = await _locked_search_row(session, search_id)
            earlier_attempts = row.attempts[: attempt_number - 1]
            row.attempts = [*earlier_attempts, planned_attempt]
            session.add(row)

    async def record_failed_sources(
        self, search_id: int, attempt_number: int, sources: Sequence[str]
    ) -> None:
        async with self._session_factory() as session, session.begin():
            row = await _locked_search_row(session, search_id)
            row.failed_sources = {**row.failed_sources, str(attempt_number): list(sources)}
            session.add(row)

    async def record_shortlist(self, search_id: int, job_ids: Sequence[int]) -> None:
        await self._update_search(search_id, shortlist=list(job_ids))

    async def save_match(
        self, search_id: int, job_id: int, match: Match | None, shortlist_rank: int
    ) -> None:
        new_match = insert(_SearchMatchRow).values(
            search_id=search_id, job_id=job_id, rank=shortlist_rank, **_match_columns(match)
        )
        upsert = new_match.on_conflict_do_update(
            index_elements=["search_id", "job_id"],
            set_={
                "rank": new_match.excluded.rank,
                "score": new_match.excluded.score,
                "reasons": new_match.excluded.reasons,
            },
        )
        async with self._session_factory() as session, session.begin():
            await session.exec(upsert)

    async def matches(self, search_id: int) -> tuple[SearchMatch, ...]:
        async with self._engine.connect() as connection:
            result = await connection.execute(_MATCHES_BEST_FIRST, {"search_id": search_id})
            rows = result.all()
        return tuple(
            SearchMatch(job_id=row.job_id, match=_match_from(row.score, row.reasons))
            for row in rows
        )

    async def rank_matches(self, search_id: int) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(_RANK_MATCHES, {"search_id": search_id})

    async def mark_running(self, search_id: int) -> None:
        try:
            await self._update_search(
                search_id, status=SearchStatus.RUNNING.value, interruption_reason=None
            )
        except IntegrityError as error:
            raise await self._already_running_from(error) from error

    async def mark_completed(self, search_id: int, finished_at: datetime) -> None:
        await self._update_search(
            search_id,
            status=SearchStatus.COMPLETED.value,
            interruption_reason=None,
            finished_at=finished_at,
        )

    async def mark_interrupted(self, search_id: int, reason: InterruptionReason) -> None:
        await self._update_search(
            search_id, status=SearchStatus.INTERRUPTED.value, interruption_reason=reason.value
        )

    async def _update_search(self, search_id: int, **columns: Any) -> None:  # noqa: ANN401 - column values of any type
        set_columns = update(_SearchRow).where(col(_SearchRow.id) == search_id).values(**columns)
        async with self._session_factory() as session, session.begin():
            await session.exec(set_columns)

    async def previous_completed_finished_at(self, search_id: int) -> datetime | None:
        this_search_start = (
            select(_SearchRow.started_at).where(_SearchRow.id == search_id).scalar_subquery()
        )
        latest_earlier_finish = select(func.max(_SearchRow.finished_at)).where(
            col(_SearchRow.finished_at) < this_search_start
        )
        async with self._session_factory() as session:
            result = await session.exec(latest_earlier_finish)
            return result.one()

    @asynccontextmanager
    async def hold_run_lock(self, search_id: int) -> AsyncGenerator[None]:
        async def lock_search(connection: AsyncConnection) -> int:
            async with connection.begin():
                await _take_run_lock(connection, search_id)
            return search_id

        async with self._holding_run_lock(lock_search):
            yield

    @asynccontextmanager
    async def _holding_run_lock(
        self, take_lock: Callable[[AsyncConnection], Awaitable[int]]
    ) -> AsyncGenerator[int]:
        """Hold the run lock that take_lock takes, and returns the Search ID of, until exit.

        A session-level advisory lock lives as long as its connection, so the lock gets a
        connection of its own, which holds no transaction while the run goes on. A rollback does
        not free the lock, so if taking it fails after Postgres granted it, as when its commit is
        cancelled, the connection is closed rather than pooled, and Postgres frees the lock.
        """
        async with self._engine.connect() as connection:
            try:
                search_id = await take_lock(connection)
            except BaseException:
                await connection.invalidate()
                raise
            try:
                yield search_id
            finally:
                await _release_run_lock(connection, search_id)


async def _take_run_lock(connection: AsyncConnection, search_id: int) -> None:
    """Take the Search's session-level lock, which outlives the transaction it is taken in."""
    result = await connection.execute(_TRY_RUN_LOCK, _run_lock_keys(search_id))
    is_locked_by_us = result.scalar_one()
    if not is_locked_by_us:
        message = f"Search {search_id} is being advanced by another runner"
        raise SearchLocked(message)


async def _release_run_lock(connection: AsyncConnection, search_id: int) -> None:
    """Free the lock; a lost connection has freed it already, so its error is only logged.

    Raising here would hide the error that ended the run, which is the one worth reporting.
    """
    try:
        await connection.execute(_RELEASE_RUN_LOCK, _run_lock_keys(search_id))
        await connection.commit()
    except STORE_UNREACHABLE_ERRORS:
        _logger.warning("the run lock's connection was lost; Postgres has freed the lock")


def _run_lock_keys(search_id: int) -> dict[str, int]:
    """The two advisory-lock keys of a Search's run lock."""
    return {"namespace": _SEARCH_RUN_LOCK_NAMESPACE, "search_id": search_id}


async def _locked_search_row(session: AsyncSession, search_id: int) -> _SearchRow:
    """The Search's row, locked until the transaction ends, so two writes never interleave."""
    row = await session.get(_SearchRow, search_id, with_for_update=True)
    if row is None:
        message = f"there is no Search {search_id}"
        raise LookupError(message)
    return row


def _stored_search_from(row: _SearchRow) -> StoredSearch:
    interruption_reason = (
        InterruptionReason(row.interruption_reason) if row.interruption_reason else None
    )
    return StoredSearch(
        id=row.id,
        status=SearchStatus(row.status),
        interruption_reason=interruption_reason,
        filters=Filters.model_validate(row.filters),
        attempts=_attempts_from(row),
        shortlist_job_ids=tuple(row.shortlist),
        remote_excluded_by_profile=row.remote_excluded_by_profile,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


def _attempts_from(row: _SearchRow) -> tuple[SearchAttempt, ...]:
    return tuple(
        SearchAttempt.model_validate(
            {**planned_attempt, "failed_sources": row.failed_sources.get(str(attempt_number), [])}
        )
        for attempt_number, planned_attempt in enumerate(row.attempts, start=1)
    )


def _match_columns(match: Match | None) -> dict[str, Any]:
    """The score in its own column, so SQL orders and counts by it, and the reasons beside it."""
    if match is None:
        return {"score": None, "reasons": None}
    return {"score": match.score, "reasons": match.model_dump(mode="json", exclude={"score"})}


def _match_from(score: int | None, reasons: dict[str, Any] | None) -> Match | None:
    """The stored Match; the score and reasons are written together, or both left null."""
    if score is None or reasons is None:
        return None
    return Match.model_validate({**reasons, "score": score})


class _SearchRow(SQLModel, table=True):
    __tablename__ = "searches"
    # At most one running Search: a second guard behind the run lock.
    __table_args__ = (
        Index(
            _ONE_RUNNING_SEARCH_INDEX,
            "status",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
    )

    id: int = Field(sa_column=Column(Integer, Identity(), primary_key=True))
    status: str = Field(sa_type=Text)
    interruption_reason: str | None = Field(default=None, sa_type=Text)
    filters: Any = Field(sa_column=Column(JSONB, nullable=False))
    # One planned attempt per entry, in attempt order.
    attempts: Any = Field(sa_column=Column(JSONB, nullable=False))
    # The Sources that failed, keyed by attempt number; an attempt with none may be absent.
    failed_sources: Any = Field(sa_column=Column(JSONB, nullable=False))
    # The latest attempt's Shortlist Job IDs, best first.
    shortlist: Any = Field(sa_column=Column(JSONB, nullable=False))
    remote_excluded_by_profile: bool = Field(sa_column=Column(Boolean, nullable=False))
    started_at: datetime = Field(sa_type=UtcDateTime)
    finished_at: datetime | None = Field(default=None, sa_type=UtcDateTime)


class _SearchMatchRow(SQLModel, table=True):
    __tablename__ = "search_matches"

    search_id: int = Field(
        sa_column=Column(Integer, ForeignKey("searches.id", ondelete="CASCADE"), primary_key=True)
    )
    # Retention deletes Jobs; their Matches in every Search go with them.
    job_id: int = Field(
        sa_column=Column(Integer, ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True)
    )
    rank: int = Field(sa_type=Integer)
    score: int | None = Field(default=None, sa_type=Integer)
    # The Match without its score; null when the Judge's answer never fit.
    reasons: Any = Field(default=None, sa_column=Column(JSONB, nullable=True))
