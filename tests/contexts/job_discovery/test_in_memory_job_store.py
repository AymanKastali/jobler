"""The in-memory Job Store, run against the Job Store contract."""

import pytest
from job_store_contract import JobStoreContract

from jobler.contexts.job_discovery.in_memory_job_store import InMemoryJobStore
from jobler.contexts.job_discovery.job_store import JobStore


class TestInMemoryJobStoreMeetsTheContract(JobStoreContract):
    @pytest.fixture
    def job_store(self) -> JobStore:
        return InMemoryJobStore()
