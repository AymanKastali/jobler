"""The Job Store Protocol: where Jobs are kept between Searches, whatever keeps them.

The store also keeps each Job's embedding and ranks Jobs for Hybrid Retrieval: a keyword ranking
and a vector ranking, fused with reciprocal rank fusion (design §16 fixes the numbers below).
"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol

from jobler.contexts.job_discovery.filters import RetrievalFilters
from jobler.contexts.job_discovery.job import Job
from jobler.contexts.job_discovery.listing import Listing
from jobler.infrastructure.embedder import Embedding

# qwen3-embedding:0.6b gives vectors this long; another length needs a migration.
EMBEDDING_DIMENSIONS = 1024
# Each ranking keeps this many Jobs before the two are fused.
RETRIEVAL_ARM_SIZE = 200
# Reciprocal rank fusion scores a Job 1 / (RRF_K + rank) in each ranking it appears in.
RRF_K = 60


class JobStore(Protocol):
    """Keeps Jobs, each with a storage ID and the dates its Listings were first and last seen."""

    async def save_listings(
        self, listings: Sequence[Listing], seen_at: datetime
    ) -> tuple[StoredJob, ...]:
        """Store each Listing, and return the Jobs holding them, in the Listings' order.

        A new identity becomes a new Job first and last seen at seen_at. A known identity has its
        fields updated (the Source may have edited them) and its Job last seen at seen_at.
        """
        ...

    async def list_jobs(self, now: datetime) -> tuple[StoredJob, ...]:
        """Every Job not expired by now, most recently posted first, ties broken by ID."""
        ...

    async def find_jobs(self, job_ids: Sequence[int]) -> tuple[StoredJob, ...]:
        """The Jobs with these IDs that still exist, in the order of job_ids."""
        ...

    async def delete_expired(self, now: datetime, unseen_for: timedelta) -> int:
        """Delete every Job expired by now or not seen for longer than unseen_for; count them."""
        ...

    async def jobs_to_embed(self, model: str, now: datetime) -> tuple[StoredJob, ...]:
        """Every live Job with no embedding by this model of its current Job text, by ID."""
        ...

    async def save_embedding(self, embedded: StoredJob, model: str, embedding: Embedding) -> None:
        """Keep the embedding of the embedded Job's text; a Job deleted meanwhile is skipped.

        The fingerprint kept is of the Job text as embedded, so a Listing edited meanwhile leaves
        the Job needing a new embedding. An embedding of another length than EMBEDDING_DIMENSIONS
        raises ValueError.
        """
        ...

    async def retrieve(
        self, query: RetrievalQuery, now: datetime, limit: int
    ) -> tuple[StoredJob, ...]:
        """At most limit live Jobs the Filters admit, best first by Hybrid Retrieval, ties by ID."""
        ...


@dataclass(frozen=True)
class StoredJob:
    """A Job as the store keeps it: the domain Job stays free of storage IDs and dates."""

    id: int
    job: Job
    first_seen_at: datetime
    last_seen_at: datetime


@dataclass(frozen=True)
class RetrievalQuery:
    """What Hybrid Retrieval ranks Jobs against: keyword phrases, a query embedding and Filters.

    A Job matching any phrase is a keyword hit; one matching more phrases ranks higher. Both
    rankings hold only the Jobs the Filters admit.
    """

    keyword_phrases: tuple[str, ...]
    embedding: Embedding
    filters: RetrievalFilters = field(default_factory=RetrievalFilters)


def job_text_sha256(job: Job) -> str:
    """The fingerprint kept beside an embedding: a different one means the Job text was edited."""
    return hashlib.sha256(job.text.encode()).hexdigest()


def refuse_wrong_dimensions(embedding: Embedding) -> None:
    """Refuse an embedding the store's vector column cannot hold."""
    dimensions = len(embedding)
    fits_vector_column = dimensions == EMBEDDING_DIMENSIONS
    if fits_vector_column:
        return
    message = (
        f"the embedding has {dimensions} dimensions, but the store holds {EMBEDDING_DIMENSIONS}: "
        "a different embedding model needs a migration"
    )
    raise ValueError(message)
