"""The in-memory Job Store: a dict-backed store for tests, gone when the process ends.

Its Hybrid Retrieval has the Postgres store's shape in plain Python: the keyword ranking counts
the query's phrases in each Job text, and the vector ranking uses cosine similarity.
"""

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from itertools import count

from jobler.contexts.job_discovery.job import Job
from jobler.contexts.job_discovery.job_store import (
    RETRIEVAL_ARM_SIZE,
    RRF_K,
    RetrievalQuery,
    StoredJob,
    job_text_sha256,
    refuse_wrong_dimensions,
)
from jobler.contexts.job_discovery.listing import Listing
from jobler.infrastructure.embedder import Embedding

_WORD = re.compile(r"\w+")


class InMemoryJobStore:
    """Keeps Jobs in a dict, one per Listing identity, with IDs counted from 1."""

    def __init__(self) -> None:
        # Listings with the same identity are equal, so a re-fetched Listing finds its Job.
        self._stored_jobs: dict[Listing, StoredJob] = {}
        self._next_ids = count(start=1)
        self._embeddings_by_job_id: dict[int, _StoredEmbedding] = {}

    async def save_listings(
        self, listings: Sequence[Listing], seen_at: datetime
    ) -> tuple[StoredJob, ...]:
        return tuple(self._save_listing(listing, seen_at) for listing in listings)

    def _save_listing(self, listing: Listing, seen_at: datetime) -> StoredJob:
        known_job = self._stored_jobs.get(listing)
        stored = (
            self._new_job(listing, seen_at)
            if known_job is None
            else _seen_again(known_job, listing, seen_at)
        )
        self._stored_jobs[listing] = stored
        return stored

    def _new_job(self, listing: Listing, seen_at: datetime) -> StoredJob:
        return StoredJob(
            id=next(self._next_ids),
            job=Job((listing,)),
            first_seen_at=seen_at,
            last_seen_at=seen_at,
        )

    async def list_jobs(self, now: datetime) -> tuple[StoredJob, ...]:
        live_jobs = [
            stored for stored in self._stored_jobs.values() if not stored.job.has_expired_by(now)
        ]
        return tuple(sorted(live_jobs, key=_most_recently_posted_first))

    async def find_jobs(self, job_ids: Sequence[int]) -> tuple[StoredJob, ...]:
        stored_by_id = {stored.id: stored for stored in self._stored_jobs.values()}
        return tuple(stored_by_id[job_id] for job_id in job_ids if job_id in stored_by_id)

    async def delete_expired(self, now: datetime, unseen_for: timedelta) -> int:
        listings_to_delete = [
            listing
            for listing, stored in self._stored_jobs.items()
            if _is_expired_or_long_unseen(stored, now, unseen_for)
        ]
        for listing in listings_to_delete:
            deleted = self._stored_jobs.pop(listing)
            self._embeddings_by_job_id.pop(deleted.id, None)
        return len(listings_to_delete)

    async def jobs_to_embed(self, model: str, now: datetime) -> tuple[StoredJob, ...]:
        jobs_needing_embedding = [
            stored for stored in self._live_jobs(now) if self._needs_embedding(stored, model)
        ]
        return tuple(sorted(jobs_needing_embedding, key=_by_id))

    async def save_embedding(self, embedded: StoredJob, model: str, embedding: Embedding) -> None:
        refuse_wrong_dimensions(embedding)
        was_deleted_meanwhile = not self._holds_job_with_id(embedded.id)
        if was_deleted_meanwhile:
            return
        self._embeddings_by_job_id[embedded.id] = _StoredEmbedding(
            model=model, job_text_sha256=job_text_sha256(embedded.job), embedding=embedding
        )

    async def retrieve(
        self, query: RetrievalQuery, now: datetime, limit: int
    ) -> tuple[StoredJob, ...]:
        admitted_jobs = [
            stored for stored in self._live_jobs(now) if query.filters.admits(stored.job)
        ]
        admitted_jobs.sort(key=_by_id)
        keyword_ranking = _keyword_ranking(admitted_jobs, query.keyword_phrases)
        vector_ranking = self._vector_ranking(admitted_jobs, query.embedding)
        fused_ranking = _fused(keyword_ranking, vector_ranking)
        return tuple(fused_ranking[:limit])

    def _live_jobs(self, now: datetime) -> list[StoredJob]:
        return [
            stored for stored in self._stored_jobs.values() if not stored.job.has_expired_by(now)
        ]

    def _needs_embedding(self, stored: StoredJob, model: str) -> bool:
        stored_embedding = self._embeddings_by_job_id.get(stored.id)
        if stored_embedding is None:
            return True
        is_by_another_model = stored_embedding.model != model
        text_was_edited = stored_embedding.job_text_sha256 != job_text_sha256(stored.job)
        return is_by_another_model or text_was_edited

    def _holds_job_with_id(self, job_id: int) -> bool:
        return any(stored.id == job_id for stored in self._stored_jobs.values())

    def _vector_ranking(
        self, live_jobs: Sequence[StoredJob], query_embedding: Embedding
    ) -> list[StoredJob]:
        """Embedded Jobs, most similar to the query first, ties broken by ID."""
        similarity_by_job_id = {
            stored.id: _cosine_similarity(
                self._embeddings_by_job_id[stored.id].embedding, query_embedding
            )
            for stored in live_jobs
            if stored.id in self._embeddings_by_job_id
        }
        embedded_jobs = [stored for stored in live_jobs if stored.id in similarity_by_job_id]
        nearest_first = sorted(
            embedded_jobs, key=lambda stored: (-similarity_by_job_id[stored.id], stored.id)
        )
        return nearest_first[:RETRIEVAL_ARM_SIZE]


def _keyword_ranking(
    live_jobs: Sequence[StoredJob], keyword_phrases: Sequence[str]
) -> list[StoredJob]:
    """Jobs whose text holds any of the phrases, the most phrases first, then by ID.

    Text and phrases are compared as their words only, as Postgres compares lexemes.
    """
    phrases = [_words_of(phrase) for phrase in keyword_phrases]
    phrase_count_by_job_id = {
        stored.id: sum(phrase in _words_of(stored.job.text) for phrase in phrases)
        for stored in live_jobs
    }
    matching_jobs = [stored for stored in live_jobs if phrase_count_by_job_id[stored.id] > 0]
    most_phrases_first = sorted(
        matching_jobs, key=lambda stored: (-phrase_count_by_job_id[stored.id], stored.id)
    )
    return most_phrases_first[:RETRIEVAL_ARM_SIZE]


def _words_of(text: str) -> str:
    """The text's words, lowercased, each with a space on both sides, so phrases match words."""
    words = _WORD.findall(text.casefold())
    return f" {' '.join(words)} "


def _cosine_similarity(first: Embedding, second: Embedding) -> float:
    norms_product = math.hypot(*first) * math.hypot(*second)
    if norms_product == 0:
        return 0.0
    dot_product = sum(a * b for a, b in zip(first, second, strict=True))
    return dot_product / norms_product


def _fused(*rankings: list[StoredJob]) -> list[StoredJob]:
    """Reciprocal rank fusion: each ranking adds 1 / (RRF_K + rank), ties broken by ID."""
    fused_score_by_job_id: dict[int, float] = {}
    stored_by_job_id: dict[int, StoredJob] = {}
    for ranking in rankings:
        for rank, stored in enumerate(ranking, start=1):
            rank_score = 1 / (RRF_K + rank)
            fused_score_by_job_id[stored.id] = fused_score_by_job_id.get(stored.id, 0) + rank_score
            stored_by_job_id[stored.id] = stored
    return sorted(
        stored_by_job_id.values(),
        key=lambda stored: (-fused_score_by_job_id[stored.id], stored.id),
    )


def _by_id(stored: StoredJob) -> int:
    return stored.id


def _seen_again(known_job: StoredJob, listing: Listing, seen_at: datetime) -> StoredJob:
    """The known Job, holding the Listing as the Source now reports it, last seen at seen_at."""
    return replace(known_job, job=Job((listing,)), last_seen_at=seen_at)


def _most_recently_posted_first(stored: StoredJob) -> tuple[float, int]:
    return (-stored.job.posted_at.timestamp(), stored.id)


def _is_expired_or_long_unseen(stored: StoredJob, now: datetime, unseen_for: timedelta) -> bool:
    has_expired = stored.job.has_expired_by(now)
    is_unseen_too_long = now - stored.last_seen_at > unseen_for
    return has_expired or is_unseen_too_long


@dataclass(frozen=True)
class _StoredEmbedding:
    model: str
    job_text_sha256: str
    embedding: Embedding
