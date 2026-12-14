"""The Embedder on LangChain: Ollama's embedding model through `init_embeddings`.

The provider is a setting, not code, as for the chat model.
"""

from collections.abc import Sequence
from dataclasses import dataclass

import httpx
from langchain.embeddings import init_embeddings

from jobler.infrastructure.embedder import EmbedderUnavailable, Embedding
from jobler.infrastructure.model_server_errors import UNREACHABLE_MODEL_ERRORS

# Ollama embeds this many texts per request.
EMBEDDING_BATCH_SIZE = 32
# Embedding one batch takes well under this, even on the CPU.
EMBEDDING_TIMEOUT_SECONDS = 120
# qwen3-embedding reads a query with its task named before it.
QUERY_WITH_INSTRUCTION_LAYOUT = "Instruct: {instruction}\nQuery: {text}"


@dataclass(frozen=True)
class EmbedderConnection:
    """Which embedding model to ask and where it runs."""

    provider: str
    model: str
    base_url: str


class LangChainEmbedder:
    """Embeds texts with a LangChain embeddings model, a batch at a time."""

    def __init__(self, connection: EmbedderConnection) -> None:
        self._model_name = connection.model
        # The embeddings model never closes its HTTP connections, so they go through a transport
        # owned here, which aclose closes.
        self._transport = httpx.AsyncHTTPTransport()
        self._embeddings = init_embeddings(
            connection.model,
            provider=connection.provider,
            base_url=connection.base_url,
            client_kwargs={"timeout": EMBEDDING_TIMEOUT_SECONDS},
            async_client_kwargs={"transport": self._transport},
        )

    @property
    def model(self) -> str:
        return self._model_name

    async def embed_documents(self, texts: Sequence[str]) -> tuple[Embedding, ...]:
        vectors: list[Embedding] = []
        for batch_start in range(0, len(texts), EMBEDDING_BATCH_SIZE):
            batch = list(texts[batch_start : batch_start + EMBEDDING_BATCH_SIZE])
            vectors.extend(await self._embed_batch(batch))
        return tuple(vectors)

    async def embed_query(self, instruction: str, text: str) -> Embedding:
        query_with_instruction = QUERY_WITH_INSTRUCTION_LAYOUT.format(
            instruction=instruction, text=text
        )
        [vector] = await self._embed_batch([query_with_instruction])
        return vector

    async def aclose(self) -> None:
        """Close the connections to the model's server."""
        await self._transport.aclose()

    async def _embed_batch(self, batch: list[str]) -> list[Embedding]:
        # Error messages name the model, never the texts, which may be the Candidate's.
        try:
            vectors = await self._embeddings.aembed_documents(batch)
        except UNREACHABLE_MODEL_ERRORS as error:
            message = f"the embedding model {self._model_name} did not answer"
            raise EmbedderUnavailable(message) from error
        return [tuple(vector) for vector in vectors]
