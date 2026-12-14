"""The Postgres Job Store: Jobs and their Listings in two tables, translated to domain objects here.

Nothing outside this module sees a row type. Hybrid Retrieval is one SQL query: a full-text ranking
over each Listing's search vector and a pgvector ranking over each Job's embedding, fused with
reciprocal rank fusion.
"""

from collections.abc import Sequence
from dataclasses import fields
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, cast

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    ARRAY,
    CHAR,
    Boolean,
    Column,
    Computed,
    Identity,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    bindparam,
    or_,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR, insert
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import QueryableAttribute, defer
from sqlmodel import Field, SQLModel, col, delete, select, update
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlmodel.sql.expression import Select, SelectOfScalar

from jobler.contexts.job_discovery.filters import WORD_SYMBOLS, CountryScope, RetrievalFilters
from jobler.contexts.job_discovery.job import Job
from jobler.contexts.job_discovery.job_store import (
    EMBEDDING_DIMENSIONS,
    RETRIEVAL_ARM_SIZE,
    RRF_K,
    RetrievalQuery,
    StoredJob,
    job_text_sha256,
    refuse_wrong_dimensions,
)
from jobler.contexts.job_discovery.listing import Listing, Salary, Workplace
from jobler.infrastructure.database import UtcDateTime
from jobler.infrastructure.embedder import Embedding

_LISTING_IDENTITY_CONSTRAINT = "uq_listings_source_job"
_LISTING_IDENTITY_COLUMNS = ("source", "source_job_id")
# Until Deduplication a Job's workplace, countries and salary are its one Listing's, kept on the
# jobs row where retrieval's Filters read them.
_JOB_LEVEL_LISTING_FIELDS = frozenset(
    {"workplace", "countries", "is_restricted_to_unknown_countries", "salary"}
)
_SALARY_COLUMNS = ("salary_minimum", "salary_maximum", "salary_currency", "salary_is_yearly")

# The title weighs more than the description; the english configuration drops HTML tags. Migration
# 0003 repeats this text, because migrations never import the application.
_SEARCH_VECTOR_EXPRESSION = (
    "setweight(to_tsvector('english', title), 'A') || "
    "setweight(to_tsvector('english', description), 'B')"
)

# websearch_to_tsquery reads quoted phrases joined by OR; a quote inside one would end it early.
_PHRASE_SEPARATOR = " OR "

# An HNSW scan's first pass returns at most hnsw.ef_search rows (pgvector's default is 40), so the
# vector ranking raises it to its own size, for the retrieval's transaction only. An iterative scan
# keeps walking the index, nearest first, while the Filters reject what it finds, so narrow Filters
# still fill the ranking.
_WIDEN_VECTOR_SCAN = text(f"SET LOCAL hnsw.ef_search = {RETRIEVAL_ARM_SIZE}")
_SCAN_VECTORS_UNTIL_FILLED = text("SET LOCAL hnsw.iterative_scan = strict_order")

# The live Jobs the Filters admit: RetrievalFilters.admits in SQL. An empty array, or a null, is a
# Filter left unset. Keyword patterns are whole-word regular expressions built by
# _whole_word_pattern, matched against the Job's keyword text, as Job.keyword_text writes it.
_ADMITTED_JOBS = """
    SELECT DISTINCT listings.job_id
    FROM listings JOIN jobs ON jobs.id = listings.job_id
    WHERE (listings.expires_at IS NULL OR listings.expires_at > :now)
      AND (NOT :has_country_scope OR CASE
            WHEN jobs.workplace <> 'remote'
                THEN jobs.countries && CAST(:scope_countries AS text[])
            ELSE :remote_allowed AND (
                (cardinality(jobs.countries) = 0 AND NOT jobs.is_restricted_to_unknown_countries)
                OR jobs.countries && CAST(:remote_countries AS text[])
            )
          END)
      AND (cardinality(CAST(:workplaces AS text[])) = 0
           OR jobs.workplace = ANY(CAST(:workplaces AS text[])))
      AND (CAST(:posted_after AS timestamptz) IS NULL
           OR listings.posted_at >= CAST(:posted_after AS timestamptz))
      AND (cardinality(CAST(:sources AS text[])) = 0
           OR lower(listings.source) = ANY(CAST(:sources AS text[])))
      AND (cardinality(CAST(:companies AS text[])) = 0
           OR lower(listings.company) = ANY(CAST(:companies AS text[])))
      AND (CAST(:min_salary_amount AS numeric) IS NULL
           OR jobs.salary_currency IS DISTINCT FROM CAST(:min_salary_currency AS text)
           OR jobs.salary_is_yearly IS NOT TRUE
           OR greatest(jobs.salary_minimum, jobs.salary_maximum)
              >= CAST(:min_salary_amount AS numeric))
      AND NOT EXISTS (
          SELECT 1 FROM unnest(CAST(:include_patterns AS text[])) AS include_pattern
          WHERE jobs.keyword_text !~* include_pattern
      )
      AND NOT EXISTS (
          SELECT 1 FROM unnest(CAST(:exclude_patterns AS text[])) AS exclude_pattern
          WHERE jobs.keyword_text ~* exclude_pattern
      )
"""

# A character that ends a whole word: neither alphanumeric, nor _, nor one of WORD_SYMBOLS.
_WORD_BOUNDARY_CLASS = f"[^[:alnum:]_{WORD_SYMBOLS}]"
# Characters with a meaning in Postgres regular expressions, escaped in a keyword.
_REGEX_SPECIAL_CHARACTERS = frozenset("\\^$.|?*+()[]{}")

# The GIN index serves the keyword ranking and the HNSW index the vector ranking, each filtered to
# the admitted Jobs. The fusion then sums 1 / (rrf_k + rank) over the rankings a Job appears in.
_HYBRID_RETRIEVAL = text(
    f"""
    WITH admitted_jobs AS ({_ADMITTED_JOBS}),
    keyword_hits AS (
        SELECT listings.job_id, ts_rank_cd(listings.search_vector, keyword_query) AS keyword_score
        FROM listings, websearch_to_tsquery('english', :keyword_query) AS keyword_query
        WHERE listings.search_vector @@ keyword_query
          AND listings.job_id IN (SELECT job_id FROM admitted_jobs)
        ORDER BY keyword_score DESC, listings.job_id
        LIMIT :arm_size
    ),
    keyword_ranking AS (
        SELECT job_id, row_number() OVER (ORDER BY keyword_score DESC, job_id) AS rank
        FROM keyword_hits
    ),
    nearest_jobs AS (
        SELECT id AS job_id, embedding <=> :embedding AS distance
        FROM jobs
        -- An array, not a join, so the admitted IDs filter the HNSW index scan as it walks.
        WHERE embedding IS NOT NULL AND id = ANY(ARRAY(SELECT job_id FROM admitted_jobs))
        ORDER BY distance
        LIMIT :arm_size
    ),
    vector_ranking AS (
        SELECT job_id, row_number() OVER (ORDER BY distance, job_id) AS rank
        FROM nearest_jobs
    )
    SELECT job_id, sum(1.0 / (:rrf_k + rank)) AS fused_score
    FROM (SELECT * FROM keyword_ranking UNION ALL SELECT * FROM vector_ranking) AS rankings
    GROUP BY job_id
    ORDER BY fused_score DESC, job_id
    LIMIT :limit
"""  # noqa: S608  # nosec B608 - joins constant SQL texts; every value is a bound parameter
).bindparams(bindparam("embedding", type_=Vector(EMBEDDING_DIMENSIONS)))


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
            _job_and_listing_rows()
            .where(col(_JobRow.id).in_(live_job_ids))
            .order_by(col(_ListingRow.posted_at).desc(), col(_JobRow.id), col(_ListingRow.id))
        )
        async with self._session_factory() as session:
            result = await session.exec(newest_first)
            rows = result.all()
        return _stored_jobs_from(rows)

    async def find_jobs(self, job_ids: Sequence[int]) -> tuple[StoredJob, ...]:
        requested_jobs = (
            _job_and_listing_rows()
            .where(col(_JobRow.id).in_(job_ids))
            .order_by(col(_JobRow.id), col(_ListingRow.id))
        )
        async with self._session_factory() as session:
            result = await session.exec(requested_jobs)
            rows = result.all()
        stored_by_id = {stored.id: stored for stored in _stored_jobs_from(rows)}
        return tuple(stored_by_id[job_id] for job_id in job_ids if job_id in stored_by_id)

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

    async def jobs_to_embed(self, model: str, now: datetime) -> tuple[StoredJob, ...]:
        live_jobs_by_id = (
            _job_and_listing_rows()
            .where(col(_JobRow.id).in_(_live_job_ids(now)))
            .order_by(col(_JobRow.id), col(_ListingRow.id))
        )
        async with self._session_factory() as session:
            result = await session.exec(live_jobs_by_id)
            rows = result.all()
        # The fingerprint is of the domain's Job text, which SQL cannot compute, so it is compared
        # here.
        job_rows_by_id = {job_row.id: job_row for job_row, _listing_row in rows}
        return tuple(
            stored
            for stored in _stored_jobs_from(rows)
            if _needs_embedding(job_rows_by_id[stored.id], stored.job, model)
        )

    async def save_embedding(self, embedded: StoredJob, model: str, embedding: Embedding) -> None:
        refuse_wrong_dimensions(embedding)
        # A Job deleted meanwhile has no row left, so the update changes nothing.
        keep_embedding = (
            update(_JobRow)
            .where(col(_JobRow.id) == embedded.id)
            .values(
                embedding=list(embedding),
                embedding_model=model,
                embedded_text_sha256=job_text_sha256(embedded.job),
            )
        )
        async with self._session_factory() as session, session.begin():
            await session.exec(keep_embedding)

    async def retrieve(
        self, query: RetrievalQuery, now: datetime, limit: int
    ) -> tuple[StoredJob, ...]:
        retrieval_parameters = {
            "now": now,
            "keyword_query": _websearch_query(query.keyword_phrases),
            "embedding": list(query.embedding),
            "arm_size": RETRIEVAL_ARM_SIZE,
            "rrf_k": RRF_K,
            "limit": limit,
            **_filter_parameters(query.filters),
        }
        async with self._session_factory() as session, session.begin():
            # The raw SQL runs on the session's connection, inside the same transaction.
            connection = await session.connection()
            await connection.execute(_WIDEN_VECTOR_SCAN)
            await connection.execute(_SCAN_VECTORS_UNTIL_FILLED)
            fused = await connection.execute(_HYBRID_RETRIEVAL, retrieval_parameters)
            best_first_ids = [row.job_id for row in fused.all()]
            retrieved_jobs = (
                _job_and_listing_rows()
                .where(col(_JobRow.id).in_(best_first_ids))
                .order_by(col(_JobRow.id), col(_ListingRow.id))
            )
            result = await session.exec(retrieved_jobs)
            rows = result.all()
        stored_by_id = {stored.id: stored for stored in _stored_jobs_from(rows)}
        return tuple(stored_by_id[job_id] for job_id in best_first_ids)


def _filter_parameters(filters: RetrievalFilters) -> dict[str, Any]:
    """The bound parameters of _ADMITTED_JOBS: an unset Filter is an empty array or a null."""
    min_salary = filters.min_salary
    return {
        **_country_scope_parameters(filters.country_scope),
        "workplaces": sorted(workplace.value for workplace in filters.workplaces),
        "posted_after": filters.posted_after,
        "sources": sorted(filters.sources),
        "companies": sorted(filters.companies),
        "min_salary_amount": min_salary.amount if min_salary else None,
        "min_salary_currency": min_salary.currency if min_salary else None,
        "include_patterns": [_whole_word_pattern(word) for word in filters.include_keywords],
        "exclude_patterns": [_whole_word_pattern(word) for word in filters.exclude_keywords],
    }


def _country_scope_parameters(scope: CountryScope | None) -> dict[str, Any]:
    if scope is None:
        return {
            "has_country_scope": False,
            "scope_countries": [],
            "remote_allowed": False,
            "remote_countries": [],
        }
    return {
        "has_country_scope": True,
        "scope_countries": sorted(scope.countries),
        "remote_allowed": scope.remote_allowed,
        "remote_countries": sorted(scope.remote_countries),
    }


def _whole_word_pattern(keyword: str) -> str:
    """A Postgres regular expression finding the keyword as a whole word, as contains_whole_word."""
    escaped_keyword = "".join(
        f"\\{character}" if character in _REGEX_SPECIAL_CHARACTERS else character
        for character in keyword
    )
    return f"(^|{_WORD_BOUNDARY_CLASS}){escaped_keyword}({_WORD_BOUNDARY_CLASS}|$)"


def _websearch_query(keyword_phrases: Sequence[str]) -> str:
    """The phrases quoted and joined by OR, any of which may match."""
    quoted_phrases = (f'"{_without_quotes(phrase)}"' for phrase in keyword_phrases)
    return _PHRASE_SEPARATOR.join(quoted_phrases)


def _without_quotes(phrase: str) -> str:
    return " ".join(phrase.replace('"', " ").split())


def _identity_of(listing: Listing) -> tuple[str, str]:
    return (listing.source, listing.source_job_id)


async def _save_listing(session: AsyncSession, listing: Listing, seen_at: datetime) -> StoredJob:
    """Store the Listing under a new Job, or under the Job that already holds its identity.

    The new Job is created first and dropped if the identity turns out to be known: the unique
    constraint, not a lookup, decides, so two Searches saving the same new Listing agree.
    """
    new_job_id = await _insert_job(session, listing, seen_at)
    holding_job_id = await _upsert_listing(session, listing, new_job_id)
    is_new_identity = holding_job_id == new_job_id
    if is_new_identity:
        first_seen_at = seen_at
    else:
        await _delete_job(session, new_job_id)
        first_seen_at = await _mark_job_seen(session, holding_job_id, listing, seen_at)
    return StoredJob(
        id=holding_job_id, job=Job((listing,)), first_seen_at=first_seen_at, last_seen_at=seen_at
    )


async def _insert_job(session: AsyncSession, listing: Listing, seen_at: datetime) -> int:
    new_job = insert(_JobRow).values(
        first_seen_at=seen_at, last_seen_at=seen_at, **_job_level_columns(listing)
    )
    result = await session.exec(new_job.returning(col(_JobRow.id)))
    return result.scalar_one()


async def _delete_job(session: AsyncSession, job_id: int) -> None:
    await session.exec(delete(_JobRow).where(col(_JobRow.id) == job_id))


async def _upsert_listing(session: AsyncSession, listing: Listing, new_job_id: int) -> int:
    """Insert the Listing for the new Job, or update the stored one; return its Job's ID."""
    listing_columns = _listing_table_columns(listing)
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


def _listing_table_columns(listing: Listing) -> dict[str, Any]:
    return {
        listing_field.name: getattr(listing, listing_field.name)
        for listing_field in fields(listing)
        if listing_field.name not in _JOB_LEVEL_LISTING_FIELDS
    }


def _job_level_columns(listing: Listing) -> dict[str, Any]:
    job_until_deduplication = Job((listing,))
    location_columns = {
        "workplace": listing.workplace.value,
        "countries": list(listing.countries),
        "is_restricted_to_unknown_countries": listing.is_restricted_to_unknown_countries,
        "keyword_text": job_until_deduplication.keyword_text,
    }
    return location_columns | _salary_columns(listing.salary)


def _salary_columns(salary: Salary | None) -> dict[str, Any]:
    if salary is None:
        return dict.fromkeys(_SALARY_COLUMNS)
    return {
        "salary_minimum": salary.minimum,
        "salary_maximum": salary.maximum,
        "salary_currency": salary.currency,
        "salary_is_yearly": salary.is_yearly,
    }


async def _mark_job_seen(
    session: AsyncSession, job_id: int, listing: Listing, seen_at: datetime
) -> datetime:
    """Set the Job's last seen date and its Listing's fields; return its first seen date."""
    mark_seen = (
        update(_JobRow)
        .where(col(_JobRow.id) == job_id)
        .values(last_seen_at=seen_at, **_job_level_columns(listing))
    )
    result = await session.exec(mark_seen.returning(col(_JobRow.first_seen_at)))
    return result.scalar_one()


def _job_and_listing_rows() -> Select[_JobRow, _ListingRow]:
    """Each Job joined to its Listings.

    The embedding and the search vector are only written and searched in SQL, so they are never
    loaded.
    """
    unread_columns = (_JobRow.embedding, _ListingRow.search_vector)
    never_loaded = (defer(cast("QueryableAttribute[Any]", column)) for column in unread_columns)
    return select(_JobRow, _ListingRow).join(_ListingRow).options(*never_loaded)


def _needs_embedding(job_row: _JobRow, job: Job, model: str) -> bool:
    is_by_another_model = job_row.embedding_model != model
    text_was_edited = job_row.embedded_text_sha256 != job_text_sha256(job)
    return is_by_another_model or text_was_edited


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
        listings_by_job_id.setdefault(job_row.id, []).append(_listing_from(listing_row, job_row))
    return tuple(
        StoredJob(
            id=job_id,
            job=Job(tuple(listings_by_job_id[job_id])),
            first_seen_at=job_row.first_seen_at,
            last_seen_at=job_row.last_seen_at,
        )
        for job_id, job_row in job_rows_by_id.items()
    )


def _listing_from(listing_row: _ListingRow, job_row: _JobRow) -> Listing:
    return Listing(
        source=listing_row.source,
        source_job_id=listing_row.source_job_id,
        title=listing_row.title,
        company=listing_row.company,
        location=listing_row.location,
        description=listing_row.description,
        url=listing_row.url,
        workplace=Workplace(job_row.workplace),
        posted_at=listing_row.posted_at,
        expires_at=listing_row.expires_at,
        countries=tuple(job_row.countries),
        is_restricted_to_unknown_countries=job_row.is_restricted_to_unknown_countries,
        salary=_salary_from(job_row),
    )


def _salary_from(job_row: _JobRow) -> Salary | None:
    if job_row.salary_currency is None:
        return None
    return Salary(
        minimum=job_row.salary_minimum,
        maximum=job_row.salary_maximum,
        currency=job_row.salary_currency,
        is_yearly=bool(job_row.salary_is_yearly),
    )


class _JobRow(SQLModel, table=True):
    __tablename__ = "jobs"
    __table_args__ = (
        Index(
            "ix_jobs_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: int = Field(sa_column=Column(Integer, Identity(), primary_key=True))
    first_seen_at: datetime = Field(sa_type=UtcDateTime)
    last_seen_at: datetime = Field(sa_type=UtcDateTime)
    embedding: list[float] | None = Field(
        default=None, sa_column=Column(Vector(EMBEDDING_DIMENSIONS), nullable=True)
    )
    embedding_model: str | None = Field(default=None, sa_type=Text)
    # The fingerprint of the Job text the embedding was made from.
    embedded_text_sha256: str | None = Field(default=None, sa_type=Text)
    countries: list[str] = Field(
        default_factory=list,
        sa_column=Column(ARRAY(Text), server_default=text("'{}'"), nullable=False),
    )
    is_restricted_to_unknown_countries: bool = Field(
        default=False, sa_column=Column(Boolean, server_default=text("false"), nullable=False)
    )
    workplace: str = Field(
        default=Workplace.REMOTE.value,
        sa_column=Column(Text, server_default=Workplace.REMOTE.value, nullable=False),
    )
    salary_minimum: Decimal | None = Field(default=None, sa_column=Column(Numeric, nullable=True))
    salary_maximum: Decimal | None = Field(default=None, sa_column=Column(Numeric, nullable=True))
    salary_currency: str | None = Field(default=None, sa_column=Column(CHAR(3), nullable=True))
    salary_is_yearly: bool | None = Field(default=None, sa_column=Column(Boolean, nullable=True))
    # The Job's keyword text, as Job.keyword_text writes it: SQL cannot strip HTML the same way.
    keyword_text: str = Field(default="", sa_column=Column(Text, server_default="", nullable=False))


class _ListingRow(SQLModel, table=True):
    __tablename__ = "listings"
    __table_args__ = (
        UniqueConstraint(*_LISTING_IDENTITY_COLUMNS, name=_LISTING_IDENTITY_CONSTRAINT),
        Index("ix_listings_search_vector", "search_vector", postgresql_using="gin"),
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
    posted_at: datetime = Field(sa_type=UtcDateTime)
    expires_at: datetime | None = Field(default=None, sa_type=UtcDateTime)
    search_vector: str | None = Field(
        default=None,
        sa_column=Column(TSVECTOR, Computed(_SEARCH_VECTOR_EXPRESSION, persisted=True)),
    )
