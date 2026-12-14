"""The contract every Reranker meets, run by each reranker's test class.

A test class subclasses RerankerContract and provides a `reranker` fixture.
"""

from jobler.contexts.matching.reranker import Reranker


class RerankerContract:
    """The promises of a Reranker."""

    async def test_one_score_per_document_in_order(self, reranker: Reranker) -> None:
        scores = await reranker.rerank("Python backend", ["Python APIs", "Florist", "Go APIs"])

        assert len(scores) == 3
        assert all(isinstance(score, float) for score in scores)

    async def test_no_documents_give_no_scores(self, reranker: Reranker) -> None:
        assert await reranker.rerank("Python backend", []) == ()
