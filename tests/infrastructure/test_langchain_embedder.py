"""The LangChain Embedder against a faked Ollama embed endpoint."""

import json

import httpx
import pytest
import respx

from jobler.infrastructure.embedder import EmbedderUnavailable
from jobler.infrastructure.langchain_embedder import EmbedderConnection, LangChainEmbedder

BASE_URL = "http://ollama.test:11434"
EMBED_URL = f"{BASE_URL}/api/embed"
MODEL = "qwen3-embedding:0.6b"


def embedder() -> LangChainEmbedder:
    return LangChainEmbedder(EmbedderConnection(provider="ollama", model=MODEL, base_url=BASE_URL))


def one_vector_per_input(request: httpx.Request) -> httpx.Response:
    inputs = json.loads(request.content)["input"]
    return httpx.Response(200, json={"model": MODEL, "embeddings": [[0.5, 0.5]] * len(inputs)})


async def test_documents_are_embedded_in_batches_of_32(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.post(EMBED_URL).mock(side_effect=one_vector_per_input)

    vectors = await embedder().embed_documents([f"job {number}" for number in range(70)])

    assert len(vectors) == 70
    assert vectors[0] == (0.5, 0.5)
    batch_sizes = [len(json.loads(call.request.content)["input"]) for call in route.calls]
    assert batch_sizes == [32, 32, 6]


async def test_a_query_carries_its_instruction(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.post(EMBED_URL).mock(side_effect=one_vector_per_input)

    vector = await embedder().embed_query("Find jobs", "Backend Engineer")

    sent = json.loads(route.calls.last.request.content)["input"]
    assert sent == ["Instruct: Find jobs\nQuery: Backend Engineer"]
    assert vector == (0.5, 0.5)


async def test_no_documents_make_no_call(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.post(EMBED_URL)

    assert await embedder().embed_documents([]) == ()
    assert route.call_count == 0


async def test_the_model_name_is_the_one_stored_beside_each_vector() -> None:
    assert embedder().model == MODEL


async def test_a_refused_connection_raises_embedder_unavailable(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.post(EMBED_URL).mock(side_effect=httpx.ConnectError("refused"))

    with pytest.raises(EmbedderUnavailable, match=MODEL) as raised:
        await embedder().embed_documents(["SECRET job text"])

    assert "SECRET" not in str(raised.value)


async def test_a_model_that_is_not_pulled_raises_embedder_unavailable(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.post(EMBED_URL).mock(
        return_value=httpx.Response(404, json={"error": "model not found"})
    )

    with pytest.raises(EmbedderUnavailable, match=MODEL):
        await embedder().embed_documents(["job text"])


async def test_closing_releases_the_connections() -> None:
    await embedder().aclose()
