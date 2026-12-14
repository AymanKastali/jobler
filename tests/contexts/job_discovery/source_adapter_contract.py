"""The contract every Source Adapter meets, run by each adapter's test module.

An adapter's test module subclasses SourceAdapterContract in a class named Test..., and fills in
the hooks with its own Source's faked HTTP responses.
"""

from abc import ABC, abstractmethod

import pytest
import respx

from jobler.contexts.job_discovery.source_adapter import (
    SourceAdapter,
    SourceFetchError,
    SourceQuery,
)

CONTRACT_QUERY = SourceQuery(("python", "developer"))


class SourceAdapterContract(ABC):
    """The four promises of a Source Adapter, given faked answers from its Source."""

    @abstractmethod
    def build_adapter(self) -> SourceAdapter: ...

    @abstractmethod
    def serve_one_job(self, respx_mock: respx.MockRouter) -> str:
        """Serve one job for CONTRACT_QUERY and return its source job ID."""

    @abstractmethod
    def serve_one_job_twice(self, respx_mock: respx.MockRouter) -> str:
        """Serve the same job twice for CONTRACT_QUERY and return its source job ID."""

    @abstractmethod
    def serve_no_jobs(self, respx_mock: respx.MockRouter) -> None: ...

    @abstractmethod
    def serve_server_error(self, respx_mock: respx.MockRouter) -> None: ...

    async def test_the_served_job_comes_back_as_a_listing_from_this_source(
        self, respx_mock: respx.MockRouter
    ) -> None:
        adapter = self.build_adapter()
        job_id = self.serve_one_job(respx_mock)

        listings = await adapter.fetch_listings(CONTRACT_QUERY)

        assert [listing.source_job_id for listing in listings] == [job_id]
        assert listings[0].source == adapter.terms.source

    async def test_every_listing_has_a_workplace_the_source_says_it_lists(
        self, respx_mock: respx.MockRouter
    ) -> None:
        adapter = self.build_adapter()
        self.serve_one_job(respx_mock)

        listings = await adapter.fetch_listings(CONTRACT_QUERY)

        assert listings
        assert all(listing.workplace in adapter.listed_workplaces for listing in listings)

    async def test_no_jobs_at_the_source_gives_no_listings(
        self, respx_mock: respx.MockRouter
    ) -> None:
        adapter = self.build_adapter()
        self.serve_no_jobs(respx_mock)

        listings = await adapter.fetch_listings(CONTRACT_QUERY)

        assert listings == ()

    async def test_a_job_served_twice_comes_back_once(self, respx_mock: respx.MockRouter) -> None:
        adapter = self.build_adapter()
        job_id = self.serve_one_job_twice(respx_mock)

        listings = await adapter.fetch_listings(CONTRACT_QUERY)

        assert [listing.source_job_id for listing in listings] == [job_id]

    async def test_a_failing_source_raises_source_fetch_error(
        self, respx_mock: respx.MockRouter
    ) -> None:
        adapter = self.build_adapter()
        self.serve_server_error(respx_mock)

        with pytest.raises(SourceFetchError):
            await adapter.fetch_listings(CONTRACT_QUERY)
