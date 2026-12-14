"""The Postgres Profile Store, run against the Profile Store contract on a real test database."""

from collections.abc import AsyncIterator

import pytest
from postgres_test_database import session_factory_on_empty_tables
from profile_store_contract import ProfileStoreContract

from jobler.contexts.candidate.postgres_profile_store import PostgresProfileStore

pytestmark = pytest.mark.postgres


class TestPostgresProfileStoreMeetsTheContract(ProfileStoreContract):
    @pytest.fixture
    async def profile_store(self, test_database_url: str) -> AsyncIterator[PostgresProfileStore]:
        async with session_factory_on_empty_tables(test_database_url, "profiles") as factory:
            yield PostgresProfileStore(factory)
