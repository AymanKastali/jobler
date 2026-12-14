"""The in-memory Search Store, run against the Search Store contract."""

import pytest
from search_store_contract import SearchStoreContract

from jobler.contexts.job_discovery.in_memory_job_store import InMemoryJobStore
from jobler.contexts.job_discovery.in_memory_search_store import InMemorySearchStore
from jobler.contexts.job_discovery.job_store import JobStore
from jobler.contexts.job_discovery.search_store import SearchStore


class TestInMemorySearchStoreMeetsTheContract(SearchStoreContract):
    @pytest.fixture
    def search_store(self) -> SearchStore:
        return InMemorySearchStore()

    @pytest.fixture
    def job_store(self) -> JobStore:
        return InMemoryJobStore()
