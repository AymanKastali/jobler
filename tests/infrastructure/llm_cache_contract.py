"""The behaviour every LLM Cache must have, run against each implementation."""

import json

from jobler.infrastructure.llm_cache import LlmCache, LlmCacheKey

KEY = LlmCacheKey(
    model="qwen3.5:9b", prompt_name="title", prompt_version="v1", input_sha256="c" * 64
)


class LlmCacheContract:
    """Subclass and provide an `llm_cache` fixture to run these against a cache."""

    async def test_a_missing_key_answers_none(self, llm_cache: LlmCache) -> None:
        assert await llm_cache.get(KEY) is None

    async def test_a_put_answer_is_got_back(self, llm_cache: LlmCache) -> None:
        await llm_cache.put(KEY, '{"title": "Backend Engineer"}')

        cached_answer = await llm_cache.get(KEY)

        assert cached_answer is not None
        assert json.loads(cached_answer) == {"title": "Backend Engineer"}

    async def test_a_second_put_overwrites_the_first(self, llm_cache: LlmCache) -> None:
        await llm_cache.put(KEY, '{"title": "first"}')
        await llm_cache.put(KEY, '{"title": "second"}')

        cached_answer = await llm_cache.get(KEY)

        assert cached_answer is not None
        assert json.loads(cached_answer) == {"title": "second"}

    async def test_keys_differing_only_in_prompt_version_are_separate(
        self, llm_cache: LlmCache
    ) -> None:
        next_version_key = LlmCacheKey(
            model=KEY.model,
            prompt_name=KEY.prompt_name,
            prompt_version="v2",
            input_sha256=KEY.input_sha256,
        )
        await llm_cache.put(KEY, '{"title": "v1 answer"}')

        assert await llm_cache.get(next_version_key) is None
