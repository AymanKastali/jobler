"""Fakes for the ranking collaborators: an embedder, a reranker and a Judge that follow a script."""

from collections.abc import Mapping, Sequence

from jobler.contexts.candidate.profile import Profile
from jobler.contexts.job_discovery.job import Job
from jobler.contexts.job_discovery.job_store import EMBEDDING_DIMENSIONS
from jobler.contexts.matching.match import Fit, Match
from jobler.infrastructure.embedder import Embedding

UNIT_VECTOR: Embedding = (1.0,) + (0.0,) * (EMBEDDING_DIMENSIONS - 1)


def match_scoring(score: int) -> Match:
    """A valid Match with the given score."""
    return Match(
        score=score,
        matched_skills=("Python",),
        seniority_fit=Fit.STRONG,
        location_fit=Fit.UNKNOWN,
        explanation=f"Scored {score}.",
    )


class FakeEmbedder:
    """Gives every text the same unit vector, records what it embedded, or raises a failure."""

    model = "fake-embedder"

    def __init__(self, failure: Exception | None = None) -> None:
        self.embedded_texts: list[str] = []
        self._failure = failure

    async def embed_documents(self, texts: Sequence[str]) -> tuple[Embedding, ...]:
        self._fail_if_scripted()
        self.embedded_texts.extend(texts)
        return tuple(UNIT_VECTOR for _ in texts)

    async def embed_query(self, instruction: str, text: str) -> Embedding:  # noqa: ARG002 - the Protocol's signature
        self._fail_if_scripted()
        return UNIT_VECTOR

    def _fail_if_scripted(self) -> None:
        if self._failure is not None:
            raise self._failure


class ScriptedReranker:
    """Scores each document by the first scripted word found in its title line, else 0."""

    def __init__(self, scores_by_title_word: Mapping[str, float] | None = None) -> None:
        self._scores_by_title_word = scores_by_title_word or {}

    async def rerank(self, query: str, documents: Sequence[str]) -> tuple[float, ...]:  # noqa: ARG002 - the Protocol's signature
        return tuple(self._score(document) for document in documents)

    def _score(self, document: str) -> float:
        title_words = document.splitlines()[0].split()
        for word in title_words:
            if word in self._scores_by_title_word:
                return self._scores_by_title_word[word]
        return 0.0


class ScriptedJudge:
    """Returns or raises the scripted outcome for each Job's title, and records what it judged."""

    def __init__(self, outcomes_by_title: Mapping[str, Match | Exception] | None = None) -> None:
        self.judged_titles: list[str] = []
        self._outcomes_by_title = outcomes_by_title or {}

    async def judge(self, profile: Profile, job: Job) -> Match:  # noqa: ARG002 - the Protocol's signature
        self.judged_titles.append(job.title)
        outcome = self._outcomes_by_title.get(job.title, match_scoring(50))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
