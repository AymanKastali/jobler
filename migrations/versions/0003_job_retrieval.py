"""Hybrid Retrieval: an embedding per Job and a full-text search vector per Listing.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# qwen3-embedding:0.6b's length; another embedding model needs a new migration.
EMBEDDING_DIMENSIONS = 1024
# The title weighs more than the description; the english configuration drops HTML tags.
SEARCH_VECTOR_EXPRESSION = (
    "setweight(to_tsvector('english', title), 'A') || "
    "setweight(to_tsvector('english', description), 'B')"
)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.add_column("jobs", sa.Column("embedding", Vector(EMBEDDING_DIMENSIONS), nullable=True))
    op.add_column("jobs", sa.Column("embedding_model", sa.Text(), nullable=True))
    op.add_column("jobs", sa.Column("embedded_text_sha256", sa.Text(), nullable=True))
    op.create_index(
        "ix_jobs_embedding",
        "jobs",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.add_column(
        "listings",
        sa.Column(
            "search_vector",
            postgresql.TSVECTOR(),
            sa.Computed(SEARCH_VECTOR_EXPRESSION, persisted=True),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_listings_search_vector", "listings", ["search_vector"], postgresql_using="gin"
    )


def downgrade() -> None:
    op.drop_index("ix_listings_search_vector", table_name="listings")
    op.drop_column("listings", "search_vector")
    op.drop_index("ix_jobs_embedding", table_name="jobs")
    op.drop_column("jobs", "embedded_text_sha256")
    op.drop_column("jobs", "embedding_model")
    op.drop_column("jobs", "embedding")
    op.execute("DROP EXTENSION IF EXISTS vector")
