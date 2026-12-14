"""The contract every Job Store meets, run by each store's test module.

A store's test module subclasses JobStoreContract in a class named Test..., and provides a
`job_store` fixture that returns an empty store.
"""

from collections.abc import Callable, Sequence
from dataclasses import astuple
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from jobler.contexts.candidate.profile import LocationPreferences
from jobler.contexts.job_discovery.filters import (
    CountryScope,
    Filters,
    MinimumSalary,
    RetrievalFilters,
    retrieval_filters,
)
from jobler.contexts.job_discovery.job_store import EMBEDDING_DIMENSIONS, JobStore, RetrievalQuery
from jobler.contexts.job_discovery.listing import Listing, Salary, Workplace
from jobler.infrastructure.embedder import Embedding

type MakeListing = Callable[..., Listing]

SEEN_AT = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
UNSEEN_FOR = timedelta(days=30)
MODEL = "qwen3-embedding:0.6b"
EXPIRED = NOW - timedelta(days=1)


def axis(index: int) -> Embedding:
    """A unit vector along one axis, so cosine distances are exact."""
    return tuple(1.0 if position == index else 0.0 for position in range(EMBEDDING_DIMENSIONS))


def between_axes(first: int, second: int) -> Embedding:
    """A unit vector halfway between two axes."""
    half = 0.5**0.5
    return tuple(
        half if position in {first, second} else 0.0 for position in range(EMBEDDING_DIMENSIONS)
    )


async def save_embedded(job_store: JobStore, listings: Sequence[Listing]) -> list[int]:
    """Save the Listings, each embedded on the query's axis, and return their Job IDs."""
    stored_jobs = await job_store.save_listings(listings, SEEN_AT)
    for stored in stored_jobs:
        await job_store.save_embedding(stored, MODEL, axis(0))
    return [stored.id for stored in stored_jobs]


async def retrieved_ids(job_store: JobStore, filters: RetrievalFilters) -> set[int]:
    """The IDs Hybrid Retrieval returns for a query every saved Job matches by vector."""
    query = RetrievalQuery(("Engineer",), axis(0), filters=filters)
    retrieved = await job_store.retrieve(query, NOW, 10)
    return {stored.id for stored in retrieved}


class JobStoreContract:
    """The promises of a Job Store, checked against an empty store."""

    async def test_retrieval_honours_the_workplace_filter(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        remote, hybrid = await save_embedded(
            job_store,
            [
                make_listing(source_job_id="remote"),
                make_listing(source_job_id="hybrid", workplace=Workplace.HYBRID),
            ],
        )
        filters = RetrievalFilters(workplaces=frozenset({Workplace.HYBRID}))

        assert await retrieved_ids(job_store, filters) == {hybrid}
        assert remote not in await retrieved_ids(job_store, filters)

    async def test_retrieval_honours_posted_after(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        recent, _old = await save_embedded(
            job_store,
            [
                make_listing(source_job_id="recent", posted_at=NOW - timedelta(days=1)),
                make_listing(source_job_id="old", posted_at=NOW - timedelta(days=30)),
            ],
        )
        filters = RetrievalFilters(posted_after=NOW - timedelta(days=7))

        assert await retrieved_ids(job_store, filters) == {recent}

    async def test_retrieval_honours_the_source_filter(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        _himalayas, remotive = await save_embedded(
            job_store,
            [make_listing(source="himalayas"), make_listing(source="remotive")],
        )
        filters = RetrievalFilters(sources=frozenset({"remotive"}))

        assert await retrieved_ids(job_store, filters) == {remotive}

    async def test_retrieval_honours_the_company_filter_ignoring_case(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        acme, _globex = await save_embedded(
            job_store,
            [
                make_listing(source_job_id="acme", company="ACME Corp"),
                make_listing(source_job_id="globex", company="Globex"),
            ],
        )
        filters = RetrievalFilters(companies=frozenset({"acme corp"}))

        assert await retrieved_ids(job_store, filters) == {acme}

    async def test_retrieval_honours_the_salary_floor_and_keeps_unverifiable_salaries(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        def paying(maximum: int, currency: str = "EUR", *, is_yearly: bool = True) -> Salary:
            return Salary(Decimal(maximum) / 2, Decimal(maximum), currency, is_yearly=is_yearly)

        ids = await save_embedded(
            job_store,
            [
                make_listing(source_job_id="above", salary=paying(70000)),
                make_listing(source_job_id="below", salary=paying(50000)),
                make_listing(source_job_id="none", salary=None),
                make_listing(source_job_id="dollars", salary=paying(10, "USD")),
                make_listing(source_job_id="hourly", salary=paying(10, is_yearly=False)),
                make_listing(
                    source_job_id="minimum-only",
                    salary=Salary(Decimal(60000), None, "EUR", is_yearly=True),
                ),
            ],
        )
        above, _below, no_salary, dollars, hourly, minimum_only = ids
        filters = RetrievalFilters(min_salary=MinimumSalary(amount=Decimal(60000), currency="EUR"))

        assert await retrieved_ids(job_store, filters) == {
            above,
            no_salary,
            dollars,
            hourly,
            minimum_only,
        }

    async def test_retrieval_honours_include_and_exclude_keywords_as_whole_words(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        cpp, csharp, node, cplusplusplus = await save_embedded(
            job_store,
            [
                make_listing(source_job_id="cpp", description="We write C++ and C#."),
                make_listing(source_job_id="csharp", description="We write C# only."),
                make_listing(source_job_id="node", description="Node.js, Go (golang)."),
                make_listing(source_job_id="cppp", description="We write C+++ daily."),
            ],
        )

        includes_cpp = RetrievalFilters(include_keywords=("c++",))
        excludes_cpp = RetrievalFilters(include_keywords=("C#",), exclude_keywords=("C++",))
        includes_node = RetrievalFilters(include_keywords=("node.js", "go"))
        includes_golang_stem = RetrievalFilters(include_keywords=("gola",))

        assert await retrieved_ids(job_store, includes_cpp) == {cpp}
        assert await retrieved_ids(job_store, excludes_cpp) == {csharp}
        assert await retrieved_ids(job_store, includes_node) == {node}
        assert await retrieved_ids(job_store, includes_golang_stem) == set()
        assert cplusplusplus not in await retrieved_ids(job_store, includes_cpp)

    async def test_keyword_filters_read_the_job_text_not_its_markup_or_labels(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        [marked_up] = await save_embedded(
            job_store,
            [make_listing(description="<p><strong>Python</strong> APIs.</p>")],
        )
        excludes_markup_and_labels = RetrievalFilters(
            exclude_keywords=("strong", "p", "company", "location")
        )
        includes_text_split_by_tags = RetrievalFilters(include_keywords=("Python APIs",))

        assert await retrieved_ids(job_store, excludes_markup_and_labels) == {marked_up}
        assert await retrieved_ids(job_store, includes_text_split_by_tags) == {marked_up}

    async def test_retrieval_honours_country_scope(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        remote_anywhere, remote_germany, on_site_germany, unknown = await save_embedded(
            job_store,
            [
                make_listing(source_job_id="remote-anywhere"),
                make_listing(source_job_id="remote-de", countries=("DE",)),
                make_listing(
                    source_job_id="on-site-de", countries=("DE",), workplace=Workplace.ON_SITE
                ),
                make_listing(source_job_id="unknown", is_restricted_to_unknown_countries=True),
            ],
        )
        germany = frozenset({"DE"})
        germany_with_remote = CountryScope(
            countries=germany, remote_allowed=True, remote_countries=germany
        )
        france_without_remote = CountryScope(
            countries=frozenset({"FR"}), remote_allowed=False, remote_countries=frozenset()
        )

        in_germany = await retrieved_ids(
            job_store, RetrievalFilters(country_scope=germany_with_remote)
        )
        in_france = await retrieved_ids(
            job_store, RetrievalFilters(country_scope=france_without_remote)
        )

        assert in_germany == {remote_anywhere, remote_germany, on_site_germany}
        assert unknown not in in_germany
        assert in_france == set()

    async def test_retrieval_with_default_filters_admits_every_unrestricted_remote_job(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        remote, _on_site = await save_embedded(
            job_store,
            [
                make_listing(source_job_id="remote"),
                make_listing(
                    source_job_id="on-site", countries=("DE",), workplace=Workplace.ON_SITE
                ),
            ],
        )
        default_profile_filters = retrieval_filters(Filters(), LocationPreferences(), NOW)

        assert await retrieved_ids(job_store, default_profile_filters) == {remote}

    async def test_retrieval_with_no_filters_admits_every_live_job(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        ids = await save_embedded(
            job_store,
            [
                make_listing(source_job_id="remote"),
                make_listing(
                    source_job_id="on-site", countries=("DE",), workplace=Workplace.ON_SITE
                ),
            ],
        )

        assert await retrieved_ids(job_store, RetrievalFilters()) == set(ids)

    async def test_a_filtered_out_job_never_appears_through_the_vector_arm(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        nearest, farther = await job_store.save_listings(
            [
                make_listing(source_job_id="nearest", title="Florist", workplace=Workplace.HYBRID),
                make_listing(source_job_id="farther", title="Gardener"),
            ],
            SEEN_AT,
        )
        await job_store.save_embedding(nearest, MODEL, axis(0))
        await job_store.save_embedding(farther, MODEL, axis(1))
        remote_only = RetrievalFilters(workplaces=frozenset({Workplace.REMOTE}))

        retrieved = await job_store.retrieve(
            RetrievalQuery(("Haskell",), axis(0), filters=remote_only), NOW, 10
        )

        assert [stored.id for stored in retrieved] == [farther.id]

    async def test_countries_workplace_and_salary_round_trip(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        salary = Salary(Decimal("50000.50"), None, "EUR", is_yearly=True)
        listing = make_listing(
            countries=("DE", "FR"),
            is_restricted_to_unknown_countries=False,
            workplace=Workplace.HYBRID,
            salary=salary,
        )
        await job_store.save_listings([listing], SEEN_AT)

        [stored] = await job_store.list_jobs(NOW)

        assert stored.job.countries == ("DE", "FR")
        assert stored.job.is_restricted_to_unknown_countries is False
        assert stored.job.workplace is Workplace.HYBRID
        assert stored.job.salary == salary

    async def test_a_resaved_listing_updates_its_salary_and_countries(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        await job_store.save_listings(
            [
                make_listing(
                    countries=("DE",), salary=Salary(Decimal(1), None, "EUR", is_yearly=True)
                )
            ],
            SEEN_AT,
        )
        await job_store.save_listings(
            [make_listing(is_restricted_to_unknown_countries=True, salary=None)], SEEN_AT
        )

        [stored] = await job_store.list_jobs(NOW)

        assert stored.job.countries == ()
        assert stored.job.is_restricted_to_unknown_countries is True
        assert stored.job.salary is None

    async def test_find_jobs_keeps_the_requested_order_and_skips_missing_ids(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        first, second = await job_store.save_listings(
            [make_listing(source_job_id="a"), make_listing(source_job_id="b")], SEEN_AT
        )
        missing_id = second.id + 100

        found = await job_store.find_jobs([second.id, missing_id, first.id])

        assert [stored.id for stored in found] == [second.id, first.id]
        assert found[0].job.listings == second.job.listings

    async def test_saving_a_new_listing_creates_a_job_seen_now(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        listing = make_listing()

        [stored] = await job_store.save_listings([listing], SEEN_AT)

        assert isinstance(stored.id, int)
        assert stored.job.listings == (listing,)
        assert (stored.first_seen_at, stored.last_seen_at) == (SEEN_AT, SEEN_AT)

    async def test_saving_a_known_identity_updates_it_and_keeps_its_id_and_first_seen(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        later = SEEN_AT + timedelta(hours=1)
        [first_save] = await job_store.save_listings([make_listing()], SEEN_AT)
        await job_store.save_listings([make_listing(title="Staff Engineer")], later)

        [stored] = await job_store.list_jobs(NOW)

        assert stored.job.title == "Staff Engineer"
        assert stored.id == first_save.id
        assert (stored.first_seen_at, stored.last_seen_at) == (SEEN_AT, later)

    async def test_save_returns_the_jobs_in_the_listings_order(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        listings = [make_listing(source_job_id=job_id) for job_id in ("b", "a", "c")]

        stored_jobs = await job_store.save_listings(listings, SEEN_AT)

        assert [stored.job.listings[0] for stored in stored_jobs] == listings

    async def test_list_jobs_puts_the_most_recently_posted_first_and_breaks_ties_by_id(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        newer_day = datetime(2026, 12, 10, tzinfo=UTC)
        earlier_day = datetime(2026, 12, 1, tzinfo=UTC)
        earlier, first_newer, second_newer = await job_store.save_listings(
            [
                make_listing(source_job_id="earlier", posted_at=earlier_day),
                make_listing(source_job_id="first-newer", posted_at=newer_day),
                make_listing(source_job_id="second-newer", posted_at=newer_day),
            ],
            SEEN_AT,
        )

        listed = await job_store.list_jobs(NOW)

        assert [stored.id for stored in listed] == [first_newer.id, second_newer.id, earlier.id]

    async def test_list_jobs_leaves_out_expired_jobs(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        expired = make_listing(source_job_id="expired", expires_at=NOW - timedelta(days=1))
        never_expires = make_listing(source_job_id="open", expires_at=None)
        await job_store.save_listings([expired, never_expires], SEEN_AT)

        listed = await job_store.list_jobs(NOW)

        assert [stored.job.listings for stored in listed] == [(never_expires,)]

    async def test_delete_expired_removes_expired_and_long_unseen_jobs_and_counts_them(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        expired = make_listing(source_job_id="expired", expires_at=NOW - timedelta(days=1))
        await job_store.save_listings([expired], NOW)
        await job_store.save_listings(
            [make_listing(source_job_id="unseen-31-days")], NOW - timedelta(days=31)
        )
        await job_store.save_listings(
            [make_listing(source_job_id="unseen-30-days")], NOW - UNSEEN_FOR
        )
        await job_store.save_listings([make_listing(source_job_id="fresh")], NOW)

        deleted_count = await job_store.delete_expired(NOW, UNSEEN_FOR)

        remaining = await job_store.list_jobs(NOW)
        remaining_ids = {stored.job.listings[0].source_job_id for stored in remaining}
        assert deleted_count == 2
        assert remaining_ids == {"unseen-30-days", "fresh"}

    async def test_the_round_trip_keeps_every_listing_field(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        two_hours_east = timezone(timedelta(hours=2))
        listing = make_listing(
            posted_at=datetime(2026, 12, 1, 9, 30, tzinfo=two_hours_east),
            expires_at=datetime(2027, 1, 1, tzinfo=UTC),
        )
        await job_store.save_listings([listing], SEEN_AT)

        [stored] = await job_store.list_jobs(NOW)

        assert astuple(stored.job.listings[0]) == astuple(listing)

    async def test_the_round_trip_keeps_a_missing_expiry_date(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        await job_store.save_listings([make_listing(expires_at=None)], SEEN_AT)

        [stored] = await job_store.list_jobs(NOW)

        assert stored.job.listings[0].expires_at is None

    async def test_a_new_job_needs_embedding(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        [stored] = await job_store.save_listings([make_listing()], SEEN_AT)

        to_embed = await job_store.jobs_to_embed(MODEL, NOW)

        assert [each.id for each in to_embed] == [stored.id]

    async def test_a_job_embedded_by_this_model_with_unchanged_text_needs_none(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        [stored] = await job_store.save_listings([make_listing()], SEEN_AT)
        await job_store.save_embedding(stored, MODEL, axis(0))

        assert await job_store.jobs_to_embed(MODEL, NOW) == ()

    async def test_a_job_embedded_by_another_model_needs_embedding(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        [stored] = await job_store.save_listings([make_listing()], SEEN_AT)
        await job_store.save_embedding(stored, "old-model", axis(0))

        to_embed = await job_store.jobs_to_embed(MODEL, NOW)

        assert [each.id for each in to_embed] == [stored.id]

    async def test_a_job_whose_listing_text_was_edited_needs_embedding(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        [stored] = await job_store.save_listings([make_listing()], SEEN_AT)
        await job_store.save_embedding(stored, MODEL, axis(0))
        await job_store.save_listings([make_listing(description="Build APIs in Go.")], NOW)

        to_embed = await job_store.jobs_to_embed(MODEL, NOW)

        assert [each.id for each in to_embed] == [stored.id]
        assert to_embed[0].job.description == "Build APIs in Go."

    async def test_an_embedding_of_text_edited_meanwhile_leaves_the_job_needing_one(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        [before_the_edit] = await job_store.save_listings([make_listing()], SEEN_AT)
        await job_store.save_listings([make_listing(description="Build APIs in Go.")], NOW)
        await job_store.save_embedding(before_the_edit, MODEL, axis(0))

        to_embed = await job_store.jobs_to_embed(MODEL, NOW)

        assert [each.id for each in to_embed] == [before_the_edit.id]

    async def test_a_phrase_with_quotes_inside_still_matches(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        [stored] = await job_store.save_listings(
            [make_listing(title="Senior Rockstar Dev")], SEEN_AT
        )

        retrieved = await job_store.retrieve(
            RetrievalQuery(('Senior "Rockstar" Dev',), axis(0)), NOW, 10
        )

        assert [each.id for each in retrieved] == [stored.id]

    async def test_an_expired_job_never_needs_embedding(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        await job_store.save_listings([make_listing(expires_at=EXPIRED)], SEEN_AT)

        assert await job_store.jobs_to_embed(MODEL, NOW) == ()

    async def test_an_embedding_of_the_wrong_length_is_refused(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        [stored] = await job_store.save_listings([make_listing()], SEEN_AT)

        with pytest.raises(ValueError, match="1024"):
            await job_store.save_embedding(stored, MODEL, (1.0, 0.0))

    async def test_a_job_sharing_the_keyword_terms_outranks_one_sharing_none(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        florist, python = await job_store.save_listings(
            [
                make_listing(source_job_id="florist", title="Florist", description="Flowers."),
                make_listing(source_job_id="python", title="Python Developer"),
            ],
            SEEN_AT,
        )

        retrieved = await job_store.retrieve(RetrievalQuery(("Python",), axis(0)), NOW, 10)

        assert [each.id for each in retrieved] == [python.id]
        assert florist.id not in {each.id for each in retrieved}

    async def test_the_job_nearest_the_query_vector_comes_first(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        farther, nearer = await job_store.save_listings(
            [make_listing(source_job_id="farther"), make_listing(source_job_id="nearer")], SEEN_AT
        )
        await job_store.save_embedding(farther, MODEL, axis(1))
        await job_store.save_embedding(nearer, MODEL, axis(0))

        retrieved = await job_store.retrieve(RetrievalQuery(("Haskell",), axis(0)), NOW, 10)

        assert [each.id for each in retrieved] == [nearer.id, farther.id]

    async def test_a_job_first_in_both_arms_outranks_jobs_first_in_one(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        keyword_only, both, vector_only = await job_store.save_listings(
            [
                make_listing(source_job_id="b", title="Python Developer"),
                make_listing(source_job_id="a", title="Python Developer"),
                make_listing(source_job_id="c", title="Florist", description="Flowers."),
            ],
            SEEN_AT,
        )
        await job_store.save_embedding(keyword_only, MODEL, axis(1))
        await job_store.save_embedding(both, MODEL, axis(0))
        await job_store.save_embedding(vector_only, MODEL, between_axes(0, 1))

        retrieved = await job_store.retrieve(RetrievalQuery(("Python",), axis(0)), NOW, 10)

        assert retrieved[0].id == both.id

    async def test_a_job_with_no_embedding_is_still_found_by_keyword(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        [stored] = await job_store.save_listings([make_listing(title="Python Developer")], SEEN_AT)

        retrieved = await job_store.retrieve(RetrievalQuery(("Python",), axis(0)), NOW, 10)

        assert [each.id for each in retrieved] == [stored.id]

    async def test_expired_jobs_are_never_retrieved(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        [expired] = await job_store.save_listings(
            [make_listing(title="Python Developer", expires_at=EXPIRED)], SEEN_AT
        )
        await job_store.save_embedding(expired, MODEL, axis(0))

        assert await job_store.retrieve(RetrievalQuery(("Python",), axis(0)), NOW, 10) == ()

    async def test_retrieve_honours_the_limit(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        await job_store.save_listings(
            [make_listing(source_job_id=job_id, title="Python Developer") for job_id in "abc"],
            SEEN_AT,
        )

        retrieved = await job_store.retrieve(RetrievalQuery(("Python",), axis(0)), NOW, 2)

        assert len(retrieved) == 2

    async def test_a_keyword_query_with_symbols_runs(
        self, job_store: JobStore, make_listing: MakeListing
    ) -> None:
        await job_store.save_listings([make_listing(title="C++ Developer")], SEEN_AT)
        query = RetrievalQuery(("C++", "C#", 'Senior "Rockstar" Dev'), axis(0))

        retrieved = await job_store.retrieve(query, NOW, 10)

        assert len(retrieved) <= 1
