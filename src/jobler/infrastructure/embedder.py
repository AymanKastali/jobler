"""The Embedder: turns texts into vectors, so Jobs can be ranked by meaning.

`qwen3-embedding` expects a query to carry a task instruction and a document to carry none, and
Ollama adds neither (design §5). So a query names its task, and documents go in as they are.
"""

from collections.abc import Sequence
from typing import Protocol

type Embedding = tuple[float, ...]


class EmbedderUnavailable(Exception):
    """The embedding model could not be reached, did not answer in time, or is not installed."""


class Embedder(Protocol):
    """Embeds documents and queries with one model."""

    @property
    def model(self) -> str:
        """The embedding model's name, stored beside each vector it made."""
        ...

    async def embed_documents(self, texts: Sequence[str]) -> tuple[Embedding, ...]:
        """One vector per text, in the texts' order."""
        ...

    async def embed_query(self, instruction: str, text: str) -> Embedding:
        """The vector of a query that carries its task instruction."""
        ...
