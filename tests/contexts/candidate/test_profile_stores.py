"""The in-memory Profile Store meets the contract."""

import pytest
from profile_store_contract import ProfileStoreContract

from jobler.contexts.candidate.profile_store import InMemoryProfileStore


class TestInMemoryProfileStore(ProfileStoreContract):
    @pytest.fixture
    def profile_store(self) -> InMemoryProfileStore:
        return InMemoryProfileStore()
