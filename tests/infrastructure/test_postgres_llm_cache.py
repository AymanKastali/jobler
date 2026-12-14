"""The Postgres LLM Cache, run against the LLM Cache contract on a real test database."""

from collections.abc import AsyncIterator

import pytest
from llm_cache_contract import LlmCacheContract
from postgres_test_database import session_factory_on_empty_tables

from jobler.infrastructure.postgres_llm_cache import PostgresLlmCache

pytestmark = pytest.mark.postgres


class TestPostgresLlmCacheMeetsTheContract(LlmCacheContract):
    @pytest.fixture
    async def llm_cache(self, test_database_url: str) -> AsyncIterator[PostgresLlmCache]:
        async with session_factory_on_empty_tables(test_database_url, "llm_cache") as factory:
            yield PostgresLlmCache(factory)
