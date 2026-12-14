"""A Reranker that remembers its scores, so a repeated Search skips the slow cross-encoder.

A cross-encoder score depends only on the query and the document, so a pair already scored is never
scored again while the process runs. A changed Profile or an edited Job text is a new pair.
"""

from collections.abc import Sequence

from jobler.contexts.matching.reranker import Reranker


class CachingReranker:
    """Scores through the inner Reranker only the pairs it has not scored before."""

    def __init__(self, inner: Reranker) -> None:
        self._inner = inner
        self._score_by_pair: dict[tuple[str, str], float] = {}

    async def rerank(self, query: str, documents: Sequence[str]) -> tuple[float, ...]:
        await self._score_unscored(query, documents)
        return tuple(self._score_by_pair[query, document] for document in documents)

    async def _score_unscored(self, query: str, documents: Sequence[str]) -> None:
        unscored = [
            document
            for document in dict.fromkeys(documents)
            if (query, document) not in self._score_by_pair
        ]
        if not unscored:
            return
        scores = await self._inner.rerank(query, unscored)
        for document, score in zip(unscored, scores, strict=True):
            self._score_by_pair[query, document] = score
