"""The order-keeping and cross-encoder rerankers, against the Reranker contract."""

from collections.abc import Sequence

import pytest
from reranker_contract import RerankerContract

from jobler.contexts.matching.caching_reranker import CachingReranker
from jobler.contexts.matching.cross_encoder_reranker import CrossEncoderReranker
from jobler.contexts.matching.reranker import OrderKeepingReranker, Reranker


class TestOrderKeepingReranker(RerankerContract):
    @pytest.fixture
    def reranker(self) -> Reranker:
        return OrderKeepingReranker()

    async def test_the_first_document_scores_highest(self, reranker: Reranker) -> None:
        scores = await reranker.rerank("q", ["a", "b", "c"])

        assert list(scores) == sorted(scores, reverse=True)
        assert len(set(scores)) == 3


class LengthScoringReranker:
    """Scores each document by its length, and remembers every document it was asked to score."""

    def __init__(self) -> None:
        self.documents_scored: list[str] = []

    async def rerank(self, query: str, documents: Sequence[str]) -> tuple[float, ...]:  # noqa: ARG002
        self.documents_scored.extend(documents)
        return tuple(float(len(document)) for document in documents)


class TestCachingReranker(RerankerContract):
    @pytest.fixture
    def reranker(self) -> Reranker:
        return CachingReranker(LengthScoringReranker())

    async def test_a_repeated_rerank_scores_nothing_again(self) -> None:
        inner = LengthScoringReranker()
        reranker = CachingReranker(inner)
        await reranker.rerank("Python backend", ["Python APIs", "Florist"])

        scores = await reranker.rerank("Python backend", ["Python APIs", "Florist"])

        assert scores == (11.0, 7.0)
        assert inner.documents_scored == ["Python APIs", "Florist"]

    async def test_only_unscored_documents_reach_the_inner_reranker(self) -> None:
        inner = LengthScoringReranker()
        reranker = CachingReranker(inner)
        await reranker.rerank("Python backend", ["Python APIs"])

        scores = await reranker.rerank("Python backend", ["Go", "Python APIs", "Florist"])

        assert scores == (2.0, 11.0, 7.0)
        assert inner.documents_scored == ["Python APIs", "Go", "Florist"]

    async def test_another_query_scores_the_documents_again(self) -> None:
        inner = LengthScoringReranker()
        reranker = CachingReranker(inner)
        await reranker.rerank("Python backend", ["Python APIs"])

        await reranker.rerank("Go backend", ["Python APIs"])

        assert inner.documents_scored == ["Python APIs", "Python APIs"]


@pytest.fixture(scope="module")
def cross_encoder_reranker() -> Reranker:
    """Loaded once for the module: loading the model takes seconds."""
    return CrossEncoderReranker("BAAI/bge-reranker-v2-m3", "cpu")


@pytest.mark.models
class TestCrossEncoderReranker(RerankerContract):
    @pytest.fixture
    def reranker(self, cross_encoder_reranker: Reranker) -> Reranker:
        return cross_encoder_reranker

    async def test_a_job_in_the_profiles_field_outscores_one_in_another(
        self, reranker: Reranker
    ) -> None:
        backend_job, florist_job = await reranker.rerank(
            "Title: Backend Engineer\nSkills: Python, FastAPI, PostgreSQL",
            ["Backend Engineer building Python APIs on PostgreSQL", "Florist arranging bouquets"],
        )

        assert backend_job > florist_job
