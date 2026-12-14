"""The Postgres Job Store: Jobs and their Listings in two tables, translated to domain objects here.

Nothing outside this module sees a row type. TABLE_METADATA is what the migrations read.
"""

from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import (
    Column,
    DateTime,
    Dialect,
    Identity,
    Integer,
    TypeDecorator,
    UniqueConstraint,
    or_,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel import Field, SQLModel, col, delete, select, update
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlmodel.sql.expression import SelectOfScalar

from jobler.contexts.job_discovery.job import Job
from jobler.contexts.job_discovery.job_store import StoredJob
from jobler.contexts.job_discovery.listing import Listing

_LISTING_IDENTITY_CONSTRAINT = "uq_listings_source_job"
_LISTING_IDENTITY_COLUMNS = ("source", "source_job_id")

# Every SQLModel table joins this one MetaData, so the migrations see each of them.
TABLE_METADATA = SQLModel.metadata


class PostgresJobStore:
    """Keeps Jobs in Postgres; each call to a method is one transaction."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def save_listings(
        self, listings: Sequence[Listing], seen_at: datetime
    ) -> tuple[StoredJob, ...]:
        # Two Searches that lock the same Listings in different orders deadlock, so every save
        # takes its locks in identity order, then answers in the caller's order.
        stored_by_listing: dict[Listing, StoredJob] = {}
        async with self._session_factory() as session, session.begin():
            for listing in sorted(listings, key=_identity_of):
                stored_by_listing[listing] = await _save_listing(session, listing, seen_at)
        return tuple(stored_by_listing[listing] for listing in listings)

    async def list_jobs(self, now: datetime) -> tuple[StoredJob, ...]:
        live_job_ids = _live_job_ids(now)
        newest_first = (
            select(_JobRow, _ListingRow)
            .join(_ListingRow)
            .where(col(_JobRow.id).in_(live_job_ids))
            .order_by(col(_ListingRow.posted_at).desc(), col(_JobRow.id), col(_ListingRow.id))
        )
        async with self._session_factory() as session:
            result = await session.exec(newest_first)
            rows = result.all()
        return _stored_jobs_from(rows)

    async def delete_expired(self, now: datetime, unseen_for: timedelta) -> int:
        # The expiry check reads the Listings as they were when the delete began, so a save that
        # commits meanwhile cannot rescue its Job. The Search deletes before it saves, so its own
        # saves are never caught this way.
        live_job_ids = _live_job_ids(now)
        has_expired = col(_JobRow.id).not_in(live_job_ids)
        last_seen_too_long_ago = col(_JobRow.last_seen_at) < now - unseen_for
        expired_or_unseen = delete(_JobRow).where(or_(has_expired, last_seen_too_long_ago))
        delete_returning_ids = expired_or_unseen.returning(col(_JobRow.id))
        async with self._session_factory() as session, session.begin():
            result = await session.exec(delete_returning_ids)
            deleted_ids = result.all()
        return len(deleted_ids)


def _identity_of(listing: Listing) -> tuple[str, str]:
    return (listing.source, listing.source_job_id)


async def _save_listing(session: AsyncSession, listing: Listing, seen_at: datetime) -> StoredJob:
    """Store the Listing under a new Job, or under the Job that already holds its identity.

    The new Job is created first and dropped if the identity turns out to be known: the unique
    constraint, not a lookup, decides, so two Searches saving the same new Listing agree.
    """
    new_job_id = await _insert_job(session, seen_at)
    holding_job_id = await _upsert_listing(session, listing, new_job_id)
    is_new_identity = holding_job_id == new_job_id
    if is_new_identity:
        first_seen_at = seen_at
    else:
        await _delete_job(session, new_job_id)
        first_seen_at = await _mark_job_seen(session, holding_job_id, seen_at)
    return StoredJob(
        id=holding_job_id, job=Job((listing,)), first_seen_at=first_seen_at, last_seen_at=seen_at
    )


async def _insert_job(session: AsyncSession, seen_at: datetime) -> int:
    new_job = insert(_JobRow).values(first_seen_at=seen_at, last_seen_at=seen_at)
    result = await session.exec(new_job.returning(col(_JobRow.id)))
    return result.scalar_one()


async def _delete_job(session: AsyncSession, job_id: int) -> None:
    await session.exec(delete(_JobRow).where(col(_JobRow.id) == job_id))


async def _upsert_listing(session: AsyncSession, listing: Listing, new_job_id: int) -> int:
    """Insert the Listing for the new Job, or update the stored one; return its Job's ID."""
    listing_columns = asdict(listing)
    new_listing = insert(_ListingRow).values(job_id=new_job_id, **listing_columns)
    edited_columns = {
        column_name: new_listing.excluded[column_name]
        for column_name in listing_columns
        if column_name not in _LISTING_IDENTITY_COLUMNS
    }
    upsert = new_listing.on_conflict_do_update(
        constraint=_LISTING_IDENTITY_CONSTRAINT, set_=edited_columns
    )
    result = await session.exec(upsert.returning(col(_ListingRow.job_id)))
    return result.scalar_one()


async def _mark_job_seen(session: AsyncSession, job_id: int, seen_at: datetime) -> datetime:
    """Set the Job's last seen date, and return its first seen date."""
    mark_seen = update(_JobRow).where(col(_JobRow.id) == job_id).values(last_seen_at=seen_at)
    result = await session.exec(mark_seen.returning(col(_JobRow.first_seen_at)))
    return result.scalar_one()


def _live_job_ids(now: datetime) -> SelectOfScalar[int]:
    """The IDs of Jobs with at least one Listing that has not expired by now."""
    never_expires = col(_ListingRow.expires_at).is_(None)
    expires_later = col(_ListingRow.expires_at) > now
    return select(_ListingRow.job_id).where(or_(never_expires, expires_later))


def _stored_jobs_from(rows: Sequence[tuple[_JobRow, _ListingRow]]) -> tuple[StoredJob, ...]:
    """Group the rows, one per Listing, into Jobs, keeping the order of each Job's first row."""
    job_rows_by_id: dict[int, _JobRow] = {}
    listings_by_job_id: dict[int, list[Listing]] = {}
    for job_row, listing_row in rows:
        job_rows_by_id.setdefault(job_row.id, job_row)
        listings_by_job_id.setdefault(job_row.id, []).append(_listing_from(listing_row))
    return tuple(
        StoredJob(
            id=job_id,
            job=Job(tuple(listings_by_job_id[job_id])),
            first_seen_at=job_row.first_seen_at,
            last_seen_at=job_row.last_seen_at,
        )
        for job_id, job_row in job_rows_by_id.items()
    )


def _listing_from(row: _ListingRow) -> Listing:
    return Listing(
        source=row.source,
        source_job_id=row.source_job_id,
        title=row.title,
        company=row.company,
        location=row.location,
        description=row.description,
        url=row.url,
        posted_at=row.posted_at,
        expires_at=row.expires_at,
    )


class _UtcDateTime(TypeDecorator[datetime]):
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


class _JobRow(SQLModel, table=True):
    __tablename__ = "jobs"

    id: int = Field(sa_column=Column(Integer, Identity(), primary_key=True))
    first_seen_at: datetime = Field(sa_type=_UtcDateTime)
    last_seen_at: datetime = Field(sa_type=_UtcDateTime)


class _ListingRow(SQLModel, table=True):
    __tablename__ = "listings"
    __table_args__ = (
        UniqueConstraint(*_LISTING_IDENTITY_COLUMNS, name=_LISTING_IDENTITY_CONSTRAINT),
    )

    id: int = Field(sa_column=Column(Integer, Identity(), primary_key=True))
    job_id: int = Field(foreign_key="jobs.id", ondelete="CASCADE")
    source: str
    source_job_id: str
    title: str
    company: str
    location: str
    description: str
    url: str
    posted_at: datetime = Field(sa_type=_UtcDateTime)
    expires_at: datetime | None = Field(default=None, sa_type=_UtcDateTime)
