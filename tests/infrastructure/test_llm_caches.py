"""The in-memory LLM Cache meets the contract."""

import pytest
from llm_cache_contract import LlmCacheContract

from jobler.infrastructure.llm_cache import InMemoryLlmCache


class TestInMemoryLlmCache(LlmCacheContract):
    @pytest.fixture
    def llm_cache(self) -> InMemoryLlmCache:
        return InMemoryLlmCache()
