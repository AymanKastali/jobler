"""Searches: the Job fields the Filters read, and stored Searches with their Matches.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-14
"""

from collections.abc import Sequence
from html.parser import HTMLParser

import pycountry
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    _add_job_filter_columns()
    _create_searches()
    _create_search_matches()


def downgrade() -> None:
    op.drop_table("search_matches")
    op.drop_index("uq_searches_one_running", table_name="searches")
    op.drop_table("searches")
    _drop_job_filter_columns()


def _create_searches() -> None:
    op.create_table(
        "searches",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("interruption_reason", sa.Text(), nullable=True),
        sa.Column("filters", postgresql.JSONB(), nullable=False),
        sa.Column("attempts", postgresql.JSONB(), nullable=False),
        sa.Column("failed_sources", postgresql.JSONB(), nullable=False),
        sa.Column("shortlist", postgresql.JSONB(), nullable=False),
        sa.Column("remote_excluded_by_profile", sa.Boolean(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    # At most one running Search: a second guard behind the run's advisory lock.
    op.create_index(
        "uq_searches_one_running",
        "searches",
        ["status"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )


def _create_search_matches() -> None:
    op.create_table(
        "search_matches",
        sa.Column(
            "search_id",
            sa.Integer(),
            sa.ForeignKey("searches.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "job_id", sa.Integer(), sa.ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("score", sa.Integer(), nullable=True),
        sa.Column("reasons", postgresql.JSONB(), nullable=True),
    )


def _add_job_filter_columns() -> None:
    op.add_column(
        "jobs",
        sa.Column(
            "countries",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )
    op.add_column(
        "jobs",
        sa.Column(
            "is_restricted_to_unknown_countries",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )
    # Every Job stored before this revision came from Himalayas, which lists remote jobs only.
    op.add_column(
        "jobs", sa.Column("workplace", sa.Text(), server_default="remote", nullable=False)
    )
    op.add_column("jobs", sa.Column("salary_minimum", sa.Numeric(), nullable=True))
    op.add_column("jobs", sa.Column("salary_maximum", sa.Numeric(), nullable=True))
    op.add_column("jobs", sa.Column("salary_currency", sa.CHAR(3), nullable=True))
    op.add_column("jobs", sa.Column("salary_is_yearly", sa.Boolean(), nullable=True))
    op.add_column("jobs", sa.Column("keyword_text", sa.Text(), server_default="", nullable=False))
    _backfill_stored_jobs()


# Jobs stored before this revision came from Himalayas, whose Listing location reads "Remote,
# worldwide" or "Remote: <country>, <country>". Their countries and keyword text are rebuilt from
# the stored Listing with frozen copies of the application's rules as of this revision
# (country_codes.country_code, Job.keyword_text), because migrations never import the
# application. Their salary was never stored, so it stays unknown until the Job is fetched again.
_REMOTE_IN_COUNTRIES_PREFIX = "Remote: "
_COUNTRY_SEPARATOR = ", "
_COMMON_NAME_CODES = {
    "brunei": "BN",
    "cape verde": "CV",
    "dr congo": "CD",
    "democratic republic of the congo": "CD",
    "ivory coast": "CI",
    "kosovo": "XK",
    "macau": "MO",
    "micronesia": "FM",
    "palestine": "PS",
    "russia": "RU",
    "swaziland": "SZ",
    "turkey": "TR",
    "uk": "GB",
}
_LEADING_ARTICLE = "the "
_STORED_LISTINGS = sa.text(
    "SELECT jobs.id, listings.title, listings.company, listings.location, listings.description"
    " FROM jobs JOIN listings ON listings.job_id = jobs.id"
)
_SET_JOB_FILTER_COLUMNS = sa.text(
    "UPDATE jobs SET countries = :countries,"
    " is_restricted_to_unknown_countries = :is_restricted_to_unknown_countries,"
    " keyword_text = :keyword_text WHERE id = :id"
)


def _backfill_stored_jobs() -> None:
    connection = op.get_bind()
    for row in connection.execute(_STORED_LISTINGS).all():
        countries, is_restricted_to_unknown_countries = _countries_from(row.location)
        description_text = _plain_text(row.description)
        keyword_text = f"{row.title} {row.company} {row.location} {description_text}"
        connection.execute(
            _SET_JOB_FILTER_COLUMNS,
            {
                "id": row.id,
                "countries": list(countries),
                "is_restricted_to_unknown_countries": is_restricted_to_unknown_countries,
                "keyword_text": keyword_text,
            },
        )


def _countries_from(location: str) -> tuple[tuple[str, ...], bool]:
    """The codes of the countries the location names, and whether every name was unknown.

    The names were joined with ", ", so a name holding one ("Korea, Republic of") is first
    looked up whole; only a list that is no country by itself is split.
    """
    names_countries = location.startswith(_REMOTE_IN_COUNTRIES_PREFIX)
    if not names_countries:
        return (), False
    named_countries = location.removeprefix(_REMOTE_IN_COUNTRIES_PREFIX)
    single_country_code = _country_code(named_countries)
    if single_country_code is not None:
        return (single_country_code,), False
    names = named_countries.split(_COUNTRY_SEPARATOR)
    codes = [_country_code(name) for name in names]
    known_codes = tuple(code for code in codes if code is not None)
    every_name_was_unknown = not known_codes
    return known_codes, every_name_was_unknown


def _country_code(name: str) -> str | None:
    folded_name = name.strip().casefold().removeprefix(_LEADING_ARTICLE)
    common_name_code = _COMMON_NAME_CODES.get(folded_name)
    if common_name_code is not None:
        return common_name_code
    try:
        country = pycountry.countries.lookup(folded_name)
    except LookupError:
        return None
    return country.alpha_2


def _plain_text(html: str) -> str:
    parser = _TextCollector()
    parser.feed(html)
    parser.close()
    collapsed_lines = (" ".join(line.split()) for line in parser.text().splitlines())
    return "\n".join(line for line in collapsed_lines if line)


class _TextCollector(HTMLParser):
    _BLOCK_TAGS = frozenset({"p", "br", "li", "div", "h1", "h2", "h3", "h4", "h5", "h6"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._pieces: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:  # noqa: ARG002 - HTMLParser's signature
        self._end_line_at_block(tag)

    def handle_endtag(self, tag: str) -> None:
        self._end_line_at_block(tag)

    def handle_data(self, data: str) -> None:
        self._pieces.append(data)

    def text(self) -> str:
        return "".join(self._pieces)

    def _end_line_at_block(self, tag: str) -> None:
        if tag in self._BLOCK_TAGS:
            self._pieces.append("\n")


def _drop_job_filter_columns() -> None:
    for column_name in (
        "keyword_text",
        "salary_is_yearly",
        "salary_currency",
        "salary_maximum",
        "salary_minimum",
        "workplace",
        "is_restricted_to_unknown_countries",
        "countries",
    ):
        op.drop_column("jobs", column_name)
