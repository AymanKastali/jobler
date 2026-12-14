"""The LangChain Structured LLM against a faked Ollama HTTP API."""

import asyncio
import json

import httpx
import pytest
import respx
from pydantic import BaseModel

from jobler.infrastructure.langchain_structured_llm import LangChainStructuredLlm, LlmConnection
from jobler.infrastructure.structured_llm import LlmOutputInvalid, LlmUnavailable, Prompt

BASE_URL = "http://ollama.test:11434"
CHAT_URL = f"{BASE_URL}/api/chat"
MODEL = "qwen3.5:9b"
CONTEXT_TOKENS = 8192
PROMPT = Prompt(name="title", version="v1", text="Read the job title from the CV.", data_tag="cv")


class Answer(BaseModel):
    title: str


def llm(timeout_seconds: float = 5) -> LangChainStructuredLlm:
    connection = LlmConnection(
        provider="ollama",
        model=MODEL,
        base_url=BASE_URL,
        context_tokens=CONTEXT_TOKENS,
        timeout_seconds=timeout_seconds,
    )
    return LangChainStructuredLlm(connection)


def ollama_reply(content: str) -> httpx.Response:
    """One streamed /api/chat reply, as Ollama sends it: a single final NDJSON line."""
    final_chunk = {
        "model": MODEL,
        "created_at": "2026-12-14T00:00:00Z",
        "message": {"role": "assistant", "content": content},
        "done": True,
        "done_reason": "stop",
    }
    return httpx.Response(200, content=json.dumps(final_chunk) + "\n")


async def test_a_valid_answer_is_returned_typed(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.post(CHAT_URL).mock(
        return_value=ollama_reply('{"title": "Backend Engineer"}')
    )

    answer = await llm().generate(PROMPT, "Jane Doe", Answer)

    assert answer == Answer(title="Backend Engineer")
    assert route.call_count == 1


async def test_the_data_is_sent_inside_its_tags_after_the_prompt(
    respx_mock: respx.MockRouter,
) -> None:
    route = respx_mock.post(CHAT_URL).mock(return_value=ollama_reply('{"title": "x"}'))

    await llm().generate(PROMPT, "Jane Doe", Answer)

    body = json.loads(route.calls.last.request.content)
    assert body["messages"][0]["role"] == "system"
    assert body["messages"][0]["content"] == PROMPT.text
    assert body["messages"][1]["content"] == "<cv>\nJane Doe\n</cv>"
    assert body["options"]["temperature"] == 0
    assert body["options"]["num_ctx"] == CONTEXT_TOKENS
    assert body["think"] is False


async def test_invalid_answers_are_retried_then_refused(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.post(CHAT_URL).mock(return_value=ollama_reply('{"name": 1}'))

    with pytest.raises(LlmOutputInvalid):
        await llm().generate(PROMPT, "Jane Doe", Answer)

    assert route.call_count == 3


async def test_an_answer_that_is_not_json_is_retried_then_refused(
    respx_mock: respx.MockRouter,
) -> None:
    route = respx_mock.post(CHAT_URL).mock(return_value=ollama_reply("Backend Engineer"))

    with pytest.raises(LlmOutputInvalid):
        await llm().generate(PROMPT, "Jane Doe", Answer)

    assert route.call_count == 3


async def test_a_refused_connection_is_unavailable_without_a_retry(
    respx_mock: respx.MockRouter,
) -> None:
    route = respx_mock.post(CHAT_URL).mock(side_effect=httpx.ConnectError("refused"))

    with pytest.raises(LlmUnavailable):
        await llm().generate(PROMPT, "Jane Doe", Answer)

    assert route.call_count == 1


async def test_a_timeout_is_unavailable(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.post(CHAT_URL).mock(side_effect=httpx.ReadTimeout("slow"))

    with pytest.raises(LlmUnavailable):
        await llm().generate(PROMPT, "Jane Doe", Answer)

    assert route.call_count == 1


async def test_an_answer_slower_than_the_timeout_is_unavailable(
    respx_mock: respx.MockRouter,
) -> None:
    # A streamed answer resets a per-read timeout with every token, so the timeout must bound
    # the whole answer.
    async def slow_reply(_request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1)
        return ollama_reply('{"title": "Backend Engineer"}')

    respx_mock.post(CHAT_URL).mock(side_effect=slow_reply)

    with pytest.raises(LlmUnavailable):
        await llm(timeout_seconds=0.05).generate(PROMPT, "Jane Doe", Answer)


async def test_a_model_that_is_not_pulled_is_unavailable(respx_mock: respx.MockRouter) -> None:
    not_found = httpx.Response(404, json={"error": f"model '{MODEL}' not found"})
    route = respx_mock.post(CHAT_URL).mock(return_value=not_found)

    with pytest.raises(LlmUnavailable):
        await llm().generate(PROMPT, "Jane Doe", Answer)

    assert route.call_count == 1


async def test_no_error_message_carries_the_data(respx_mock: respx.MockRouter) -> None:
    respx_mock.post(CHAT_URL).mock(side_effect=httpx.ConnectError("refused"))

    with pytest.raises(LlmUnavailable) as raised:
        await llm().generate(PROMPT, "SECRET-CV-TEXT", Answer)

    assert "SECRET-CV-TEXT" not in str(raised.value)
