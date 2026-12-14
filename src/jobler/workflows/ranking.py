"""The ranking: every live Job against the Profile, through the funnel of design §8.

Each stage is cheaper than the next, so the expensive one sees only the best Jobs: Hybrid
Retrieval ranks every live Job, the Rerank keeps the Shortlist, and the Judge scores it.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from jobler.contexts.candidate.profile import Profile, unique_ignoring_case
from jobler.contexts.job_discovery.filters import RetrievalFilters
from jobler.contexts.job_discovery.job_store import JobStore, RetrievalQuery, StoredJob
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


async def shortlist_jobs(  # noqa: PLR0913, PLR0917 - one parameter per input the ranking reads
    profile: Profile,
    plan_terms: Sequence[str],
    filters: RetrievalFilters,
    job_store: JobStore,
    services: RankingServices,
    now: datetime,
) -> tuple[StoredJob, ...]:
    """The Shortlist: every live Job the Filters admit, retrieved, then cut by Rerank score.

    The keyword arm reads the Profile's title and skills plus the Query Plans' terms; the meaning
    arm and Rerank read the Profile.
    """
    await _embed_unembedded_jobs(job_store, services.embedder, now)
    profile_text = profile_query_text(profile)
    query_embedding = await services.embedder.embed_query(JOB_RETRIEVAL_INSTRUCTION, profile_text)
    retrieval_query = RetrievalQuery(
        keyword_phrases=_keyword_phrases(profile, plan_terms),
        embedding=query_embedding,
        filters=filters,
    )
    retrieved_jobs = await job_store.retrieve(retrieval_query, now, RERANK_CANDIDATES)
    if not retrieved_jobs:
        return ()
    return await _shortlist(profile_text, retrieved_jobs, services)


async def judge_job(profile: Profile, stored_job: StoredJob, judge: Judge) -> Match | None:
    """The Job's Match, or None when the Judge's answer never fit; an unreachable model raises."""
    try:
        return await judge.judge(profile, stored_job.job)
    except LlmOutputInvalid:
        _logger.warning("The Judge's answer for Job %s never fit the Match", stored_job.id)
        return None


def _keyword_phrases(profile: Profile, plan_terms: Sequence[str]) -> tuple[str, ...]:
    """The Profile's phrases then the plan's terms, each once ignoring case."""
    return unique_ignoring_case((*keyword_phrases(profile), *plan_terms))


async def _embed_unembedded_jobs(job_store: JobStore, embedder: Embedder, now: datetime) -> None:
    """Embed every live Job that has no embedding of its current text by this model."""
    jobs_to_embed = await job_store.jobs_to_embed(embedder.model, now)
    if not jobs_to_embed:
        return
    job_texts = [stored.job.text for stored in jobs_to_embed]
    embeddings = await embedder.embed_documents(job_texts)
    for stored, embedding in zip(jobs_to_embed, embeddings, strict=True):
        await job_store.save_embedding(stored, embedder.model, embedding)


async def _shortlist(
    profile_text: str, retrieved_jobs: tuple[StoredJob, ...], services: RankingServices
) -> tuple[StoredJob, ...]:
    """The best shortlist_size retrieved Jobs by Rerank score; ties keep the retrieval order."""
    job_texts = [stored.job.text for stored in retrieved_jobs]
    scores = await services.reranker.rerank(profile_text, job_texts)
    score_by_job_id = {
        stored.id: score for stored, score in zip(retrieved_jobs, scores, strict=True)
    }
    best_first = sorted(retrieved_jobs, key=lambda stored: -score_by_job_id[stored.id])
    return tuple(best_first[: services.shortlist_size])
