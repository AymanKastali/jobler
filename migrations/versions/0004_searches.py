"""Searches: the Job fields the Filters read, and stored Searches with their Matches.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-14
"""

from collections.abc import Sequence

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
    # The application writes the keyword text from the plain-text description. For Jobs already
    # stored, tags are dropped here and HTML entities stay escaped until the Job is fetched again.
    op.execute(
        "UPDATE jobs SET keyword_text = concat_ws(' ', listings.title, listings.company,"
        " listings.location, regexp_replace(listings.description, '<[^>]*>', ' ', 'g'))"
        " FROM listings WHERE listings.job_id = jobs.id"
    )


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
