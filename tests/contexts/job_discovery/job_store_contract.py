"""The contract every Job Store meets, run by each store's test module.

A store's test module subclasses JobStoreContract in a class named Test..., and provides a
`job_store` fixture that returns an empty store.
"""

from collections.abc import Callable
from dataclasses import astuple
from datetime import UTC, datetime, timedelta, timezone

from jobler.contexts.job_discovery.job_store import JobStore
from jobler.contexts.job_discovery.listing import Listing

type MakeListing = Callable[..., Listing]

SEEN_AT = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
UNSEEN_FOR = timedelta(days=30)


class JobStoreContract:
    """The promises of a Job Store, checked against an empty store."""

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
