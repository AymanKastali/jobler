"""The Reranker: rereads the retrieved Jobs against the Profile, more precisely than retrieval."""

from collections.abc import Sequence
from typing import Protocol


class Reranker(Protocol):
    """Scores documents against a query."""

    async def rerank(self, query: str, documents: Sequence[str]) -> tuple[float, ...]:
        """One relevance score per document, in the documents' order; higher is better."""
        ...


class OrderKeepingReranker:
    """Scores documents so their given order stands, for when the cross-encoder is switched off."""

    async def rerank(self, query: str, documents: Sequence[str]) -> tuple[float, ...]:  # noqa: ARG002 - the Protocol's signature
        document_count = len(documents)
        return tuple(float(document_count - position) for position in range(document_count))
