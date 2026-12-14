"""The cross-encoder Reranker on sentence-transformers, the one module that imports it.

The cross-encoder reads the query and a document together, so it judges relevance more precisely
than comparing two embeddings. Its input length is the model's own maximum: it cuts a long Job text
itself.
"""

import asyncio
from collections.abc import Sequence

from sentence_transformers import CrossEncoder


class CrossEncoderReranker:
    """Scores documents with a cross-encoder, loaded once, on the device from the settings."""

    def __init__(self, model_name: str, device: str) -> None:
        # Loading takes seconds and downloads the model on first use, so it happens at startup.
        self._cross_encoder = CrossEncoder(model_name, device=device)

    async def rerank(self, query: str, documents: Sequence[str]) -> tuple[float, ...]:
        if not documents:
            return ()
        query_document_pairs = [(query, document) for document in documents]
        # Scoring is CPU-bound and synchronous, so it runs in a worker thread.
        scores = await asyncio.to_thread(
            self._cross_encoder.predict, query_document_pairs, show_progress_bar=False
        )
        return tuple(float(score) for score in scores)
