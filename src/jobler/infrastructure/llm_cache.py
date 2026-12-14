"""The LLM Cache: a stored answer for every question already asked, so none is paid for twice.

An answer is keyed by the model, the Prompt Version and a hash of everything else the model was
shown: the prompt's words, the named data blocks and the answer's schema. Editing any of them is
a miss.
"""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel, ValidationError

from jobler.infrastructure.structured_llm import Prompt, StructuredLlm


@dataclass(frozen=True)
class LlmCacheKey:
    model: str
    prompt_name: str
    prompt_version: str
    input_sha256: str


def cache_key_for(
    model: str, prompt: Prompt, data: Mapping[str, str], schema: type[BaseModel]
) -> LlmCacheKey:
    """The key of the question: the model, the Prompt Version and a hash of what it was shown."""
    # Each block keeps its tag beside its text, so text moved between blocks is a different key.
    tagged_texts = [[data_tag, text] for data_tag, text in data.items()]
    model_input = [prompt.text, tagged_texts, schema.model_json_schema()]
    serialised_input = json.dumps(model_input, sort_keys=True)
    input_sha256 = hashlib.sha256(serialised_input.encode()).hexdigest()
    return LlmCacheKey(
        model=model,
        prompt_name=prompt.name,
        prompt_version=prompt.version,
        input_sha256=input_sha256,
    )


class LlmCache(Protocol):
    """Keeps answers as JSON text, by the question's key."""

    async def get(self, key: LlmCacheKey) -> str | None:
        """The stored answer, or None when the question was never answered."""
        ...

    async def put(self, key: LlmCacheKey, answer_json: str) -> None:
        """Store the answer, replacing any earlier answer to the same question."""
        ...


class InMemoryLlmCache:
    """Keeps answers in memory, for tests and the smoke test."""

    def __init__(self) -> None:
        self._answers: dict[LlmCacheKey, str] = {}

    async def get(self, key: LlmCacheKey) -> str | None:
        return self._answers.get(key)

    async def put(self, key: LlmCacheKey, answer_json: str) -> None:
        self._answers[key] = answer_json


class CachingStructuredLlm:
    """A Structured LLM that answers from the LLM Cache, and asks the inner one only on a miss."""

    def __init__(self, inner: StructuredLlm, cache: LlmCache, model: str) -> None:
        self._inner = inner
        self._cache = cache
        self._model = model

    async def generate[T: BaseModel](
        self, prompt: Prompt, data: Mapping[str, str], schema: type[T]
    ) -> T:
        key = cache_key_for(self._model, prompt, data, schema)
        cached_answer = await self._cached_answer(key, schema)
        if cached_answer is not None:
            return cached_answer
        fresh_answer = await self._inner.generate(prompt, data, schema)
        await self._cache.put(key, fresh_answer.model_dump_json())
        return fresh_answer

    async def _cached_answer[T: BaseModel](self, key: LlmCacheKey, schema: type[T]) -> T | None:
        """The stored answer as the schema's type; one that no longer fits counts as a miss."""
        answer_json = await self._cache.get(key)
        if answer_json is None:
            return None
        try:
            return schema.model_validate_json(answer_json)
        except ValidationError:
            return None
