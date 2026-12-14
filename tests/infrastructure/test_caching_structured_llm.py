"""The caching Structured LLM: a cached answer is never asked for twice."""

import json
from collections.abc import Mapping

import pytest
from pydantic import BaseModel

from jobler.infrastructure.llm_cache import CachingStructuredLlm, InMemoryLlmCache, cache_key_for
from jobler.infrastructure.structured_llm import LlmOutputInvalid, Prompt

MODEL = "qwen3.5:9b"
PROMPT = Prompt(name="title", version="v1", text="Read the job title.", data_tags=("cv",))
DATA = {"cv": "Jane Doe, Backend Engineer"}


class Answer(BaseModel):
    title: str


FRESH_ANSWER = Answer(title="Backend Engineer")


class RecordingStructuredLlm:
    """Counts its calls, and returns the configured answer or raises the configured error."""

    def __init__(self, outcome: BaseModel | Exception = FRESH_ANSWER) -> None:
        self.calls = 0
        self._outcome = outcome

    async def generate[T: BaseModel](
        self,
        prompt: Prompt,  # noqa: ARG002 - the Protocol's signature
        data: Mapping[str, str],  # noqa: ARG002 - the Protocol's signature
        schema: type[T],
    ) -> T:
        self.calls += 1
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return schema.model_validate(self._outcome.model_dump())


def caching(
    cache: InMemoryLlmCache, inner: RecordingStructuredLlm | None = None
) -> CachingStructuredLlm:
    return CachingStructuredLlm(inner or RecordingStructuredLlm(), cache, MODEL)


async def test_a_hit_skips_the_inner_llm() -> None:
    inner = RecordingStructuredLlm()
    llm = caching(InMemoryLlmCache(), inner)

    first_answer = await llm.generate(PROMPT, DATA, Answer)
    second_answer = await llm.generate(PROMPT, DATA, Answer)

    assert inner.calls == 1
    assert first_answer == second_answer == FRESH_ANSWER


async def test_an_edited_prompt_text_misses() -> None:
    inner = RecordingStructuredLlm()
    llm = caching(InMemoryLlmCache(), inner)
    edited_prompt = Prompt(PROMPT.name, PROMPT.version, "Read the title, please.", PROMPT.data_tags)

    await llm.generate(PROMPT, DATA, Answer)
    await llm.generate(edited_prompt, DATA, Answer)

    assert inner.calls == 2


async def test_a_stale_cached_answer_is_replaced() -> None:
    cache = InMemoryLlmCache()
    key = cache_key_for(MODEL, PROMPT, DATA, Answer)
    await cache.put(key, '{"name": "old shape"}')

    answer = await caching(cache).generate(PROMPT, DATA, Answer)

    assert answer == FRESH_ANSWER
    cached_answer = await cache.get(key)
    assert cached_answer is not None
    assert json.loads(cached_answer) == FRESH_ANSWER.model_dump()


async def test_a_failed_generation_is_never_stored() -> None:
    cache = InMemoryLlmCache()
    failing_llm = caching(cache, RecordingStructuredLlm(LlmOutputInvalid("no fit")))

    with pytest.raises(LlmOutputInvalid):
        await failing_llm.generate(PROMPT, DATA, Answer)

    assert await cache.get(cache_key_for(MODEL, PROMPT, DATA, Answer)) is None


def test_the_key_differs_when_text_moves_from_one_block_to_the_other() -> None:
    prompt = Prompt("judge", "v1", "Compare <profile> with <job>.", ("profile", "job"))

    first = cache_key_for("m", prompt, {"profile": "ab", "job": ""}, Answer)
    second = cache_key_for("m", prompt, {"profile": "a", "job": "b"}, Answer)

    assert first != second
