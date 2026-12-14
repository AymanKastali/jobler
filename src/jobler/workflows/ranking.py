"""The ranking: every live Job against the Profile, through the funnel of design §8.

Each stage is cheaper than the next, so the expensive one sees only the best Jobs: Hybrid
Retrieval ranks every live Job, the Rerank keeps the Shortlist, and the Judge scores it.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from jobler.contexts.candidate.profile import Profile
from jobler.contexts.candidate.profile_store import ProfileStore
from jobler.contexts.job_discovery.job_store import JobStore, RetrievalQuery, StoredJob
from jobler.contexts.job_discovery.source_adapter import SourceAdapter
from jobler.contexts.matching.judge import Judge
from jobler.contexts.matching.match import Match
from jobler.contexts.matching.profile_texts import (
    JOB_RETRIEVAL_INSTRUCTION,
    keyword_phrases,
    profile_query_text,
)
from jobler.contexts.matching.reranker import Reranker
from jobler.infrastructure.embedder import Embedder
from jobler.infrastructure.structured_llm import LlmOutputInvalid
from jobler.workflows.clock import Clock
from jobler.workflows.search import UNSEEN_JOB_RETENTION, run_search

# Design §16: Hybrid Retrieval hands this many Jobs to the Rerank.
RERANK_CANDIDATES = 200

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RankingServices:
    """The ranking's collaborators, built once at startup, and the Shortlist's size."""

    embedder: Embedder
    reranker: Reranker
    judge: Judge
    shortlist_size: int


@dataclass(frozen=True)
class RankedJob:
    """A Shortlisted Job and its Match; None when the Judge's answer never fit the Match."""

    stored_job: StoredJob
    match: Match | None


@dataclass(frozen=True)
class RankedSearchResult:
    """The ranked Shortlist, and the Sources the Search could not reach."""

    ranked_jobs: tuple[RankedJob, ...]
    failed_sources: tuple[str, ...]


class NoProfileSaved(Exception):
    """A Search ranks Jobs against the Profile, and none has been saved."""


async def search_and_rank(  # noqa: PLR0913, PLR0917 - one parameter per port the Search reads
    keywords: str,
    profile_store: ProfileStore,
    source_adapters: Sequence[SourceAdapter],
    job_store: JobStore,
    services: RankingServices,
    clock: Clock,
) -> RankedSearchResult:
    """Run a Search, then rank every live Job, including those earlier Searches found.

    The Profile is loaded first, so a Search without one fails before any Source is called. Jobs
    fetched before a ranking failure stay stored.
    """
    profile = await profile_store.load()
    if profile is None:
        message = "no Profile has been saved"
        raise NoProfileSaved(message)
    search_result = await run_search(
        keywords, source_adapters, job_store, clock, retention=UNSEEN_JOB_RETENTION
    )
    ranked_jobs = await rank_jobs(profile, job_store, services, clock)
    return RankedSearchResult(ranked_jobs=ranked_jobs, failed_sources=search_result.failed_sources)


async def rank_jobs(
    profile: Profile, job_store: JobStore, services: RankingServices, clock: Clock
) -> tuple[RankedJob, ...]:
    """The Shortlist, Jobs with a Match by Match Score, then the rest, each part in Rerank order."""
    now = clock()
    await _embed_unembedded_jobs(job_store, services.embedder, now)
    profile_text = profile_query_text(profile)
    retrieved_jobs = await _retrieve_jobs(profile, profile_text, job_store, services.embedder, now)
    if not retrieved_jobs:
        return ()
    shortlist = await _shortlist(profile_text, retrieved_jobs, services)
    ranked_jobs = await _judge_each(profile, shortlist, services.judge)
    return _by_match_score(ranked_jobs)


async def _embed_unembedded_jobs(job_store: JobStore, embedder: Embedder, now: datetime) -> None:
    """Embed every live Job that has no embedding of its current text by this model."""
    jobs_to_embed = await job_store.jobs_to_embed(embedder.model, now)
    if not jobs_to_embed:
        return
    job_texts = [stored.job.text for stored in jobs_to_embed]
    embeddings = await embedder.embed_documents(job_texts)
    for stored, embedding in zip(jobs_to_embed, embeddings, strict=True):
        await job_store.save_embedding(stored, embedder.model, embedding)


async def _retrieve_jobs(
    profile: Profile, profile_text: str, job_store: JobStore, embedder: Embedder, now: datetime
) -> tuple[StoredJob, ...]:
    query_embedding = await embedder.embed_query(JOB_RETRIEVAL_INSTRUCTION, profile_text)
    query = RetrievalQuery(keyword_phrases=keyword_phrases(profile), embedding=query_embedding)
    return await job_store.retrieve(query, now, RERANK_CANDIDATES)


async def _shortlist(
    profile_text: str, retrieved_jobs: tuple[StoredJob, ...], services: RankingServices
) -> list[StoredJob]:
    """The best shortlist_size retrieved Jobs by Rerank score; ties keep the retrieval order."""
    job_texts = [stored.job.text for stored in retrieved_jobs]
    scores = await services.reranker.rerank(profile_text, job_texts)
    score_by_job_id = {
        stored.id: score for stored, score in zip(retrieved_jobs, scores, strict=True)
    }
    best_first = sorted(retrieved_jobs, key=lambda stored: -score_by_job_id[stored.id])
    return best_first[: services.shortlist_size]


async def _judge_each(
    profile: Profile, shortlist: list[StoredJob], judge: Judge
) -> list[RankedJob]:
    """Judge one Job at a time: Ollama serves one request at a time, so concurrency gains nothing.

    An answer that never fits leaves its Job without a Match; an unreachable model stops it all.
    """
    ranked_jobs = []
    for stored in shortlist:
        try:
            match = await judge.judge(profile, stored.job)
        except LlmOutputInvalid:
            _logger.warning("The Judge's answer for Job %s never fit the Match", stored.id)
            match = None
        ranked_jobs.append(RankedJob(stored_job=stored, match=match))
    return ranked_jobs


def _by_match_score(ranked_jobs: list[RankedJob]) -> tuple[RankedJob, ...]:
    """Matched Jobs by Match Score, highest first, then unmatched; each part keeps its order."""
    matched = [(ranked, ranked.match) for ranked in ranked_jobs if ranked.match is not None]
    unmatched = [ranked for ranked in ranked_jobs if ranked.match is None]
    matched_best_first = sorted(matched, key=lambda pair: pair[1].score, reverse=True)
    return (*(ranked for ranked, _match in matched_best_first), *unmatched)
