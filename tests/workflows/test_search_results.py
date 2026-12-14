"""Reading a Search's result: its ranked Jobs with their Matches, New Jobs and salary labels."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from ranking_fakes import match_scoring
from search_fakes import create_running_search

from jobler.contexts.job_discovery.filters import Filters, MinimumSalary
from jobler.contexts.job_discovery.in_memory_job_store import InMemoryJobStore
from jobler.contexts.job_discovery.in_memory_search_store import InMemorySearchStore
from jobler.contexts.job_discovery.listing import Listing
from jobler.workflows.search_results import read_search_result

type MakeListing = Callable[..., Listing]

FIRST_START = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
SECOND_START = FIRST_START + timedelta(hours=1)
NO_FILTERS = Filters()


async def start_search(
    search_store: InMemorySearchStore, started_at: datetime, filters: Filters = NO_FILTERS
) -> int:
    return await create_running_search(
        search_store, filters, remote_excluded_by_profile=False, started_at=started_at
    )


async def save_jobs(
    job_store: InMemoryJobStore, make_listing: MakeListing, names: list[str], seen_at: datetime
) -> list[int]:
    listings = [make_listing(source_job_id=name, title=name) for name in names]
    stored_jobs = await job_store.save_listings(listings, seen_at)
    return [stored.id for stored in stored_jobs]


async def test_the_first_search_marks_every_job_new(make_listing: MakeListing) -> None:
    search_store, job_store = InMemorySearchStore(), InMemoryJobStore()
    [job_id] = await save_jobs(job_store, make_listing, ["Old"], FIRST_START - timedelta(days=9))
    search_id = await start_search(search_store, FIRST_START)
    await search_store.save_match(search_id, job_id, match_scoring(70), 1)

    result = await read_search_result(search_id, search_store, job_store)

    assert result is not None
    assert [ranked.is_new for ranked in result.ranked_jobs] == [True]


async def test_the_second_search_marks_only_jobs_first_seen_since_the_first_finished(
    make_listing: MakeListing,
) -> None:
    search_store, job_store = InMemorySearchStore(), InMemoryJobStore()
    first_search = await start_search(search_store, FIRST_START)
    [seen_before] = await save_jobs(
        job_store, make_listing, ["Found by the first"], FIRST_START + timedelta(minutes=1)
    )
    await search_store.mark_completed(first_search, FIRST_START + timedelta(minutes=5))
    [seen_since] = await save_jobs(
        job_store, make_listing, ["Since"], FIRST_START + timedelta(minutes=10)
    )
    second_search = await start_search(search_store, SECOND_START)
    await search_store.save_match(second_search, seen_before, match_scoring(80), 1)
    await search_store.save_match(second_search, seen_since, match_scoring(70), 2)

    result = await read_search_result(second_search, search_store, job_store)

    assert result is not None
    assert [(ranked.stored_job.id, ranked.is_new) for ranked in result.ranked_jobs] == [
        (seen_before, False),
        (seen_since, True),
    ]


async def test_min_match_score_leaves_out_low_matches_but_keeps_unscored_ones(
    make_listing: MakeListing,
) -> None:
    search_store, job_store = InMemorySearchStore(), InMemoryJobStore()
    high, low, unscored = await save_jobs(
        job_store, make_listing, ["High", "Low", "Unscored"], FIRST_START
    )
    search_id = await start_search(search_store, FIRST_START, Filters(min_match_score=60))
    await search_store.save_match(search_id, high, match_scoring(60), 1)
    await search_store.save_match(search_id, low, match_scoring(59), 2)
    await search_store.save_match(search_id, unscored, None, 3)

    result = await read_search_result(search_id, search_store, job_store)

    assert result is not None
    assert [ranked.stored_job.id for ranked in result.ranked_jobs] == [high, unscored]
    assert len(await search_store.matches(search_id)) == 3


async def test_a_running_search_shows_unjudged_shortlisted_jobs_after_the_matches(
    make_listing: MakeListing,
) -> None:
    search_store, job_store = InMemorySearchStore(), InMemoryJobStore()
    first, second, third = await save_jobs(job_store, make_listing, ["A", "B", "C"], FIRST_START)
    search_id = await start_search(search_store, FIRST_START)
    await search_store.record_shortlist(search_id, [third, first, second])
    await search_store.save_match(search_id, first, match_scoring(70), 2)

    result = await read_search_result(search_id, search_store, job_store)

    assert result is not None
    assert [(ranked.stored_job.id, ranked.match) for ranked in result.ranked_jobs] == [
        (first, match_scoring(70)),
        (third, None),
        (second, None),
    ]


async def test_a_completed_search_shows_only_its_matches(make_listing: MakeListing) -> None:
    search_store, job_store = InMemorySearchStore(), InMemoryJobStore()
    first, second = await save_jobs(job_store, make_listing, ["A", "B"], FIRST_START)
    search_id = await start_search(search_store, FIRST_START)
    await search_store.record_shortlist(search_id, [first, second])
    await search_store.save_match(search_id, first, match_scoring(70), 1)
    await search_store.mark_completed(search_id, SECOND_START)

    result = await read_search_result(search_id, search_store, job_store)

    assert result is not None
    assert [ranked.stored_job.id for ranked in result.ranked_jobs] == [first]


async def test_a_job_deleted_since_it_was_judged_is_skipped(make_listing: MakeListing) -> None:
    search_store, job_store = InMemorySearchStore(), InMemoryJobStore()
    [kept] = await save_jobs(job_store, make_listing, ["Kept"], FIRST_START)
    [deleted] = await save_jobs(
        job_store, make_listing, ["Deleted"], FIRST_START - timedelta(days=40)
    )
    search_id = await start_search(search_store, FIRST_START)
    await search_store.save_match(search_id, kept, match_scoring(70), 1)
    await search_store.save_match(search_id, deleted, match_scoring(90), 2)
    await job_store.delete_expired(FIRST_START, timedelta(days=30))

    result = await read_search_result(search_id, search_store, job_store)

    assert result is not None
    assert [ranked.stored_job.id for ranked in result.ranked_jobs] == [kept]


async def test_salary_unverified_is_computed_from_the_searchs_floor(
    make_listing: MakeListing,
) -> None:
    search_store, job_store = InMemorySearchStore(), InMemoryJobStore()
    [job_id] = await save_jobs(job_store, make_listing, ["No salary"], FIRST_START)
    floor = Filters(min_salary=MinimumSalary(amount=Decimal(50000), currency="EUR"))
    search_id = await start_search(search_store, FIRST_START, floor)
    await search_store.save_match(search_id, job_id, match_scoring(70), 1)

    result = await read_search_result(search_id, search_store, job_store)

    assert result is not None
    assert result.ranked_jobs[0].salary_unverified is True


async def test_an_unknown_search_reads_as_none() -> None:
    assert await read_search_result(404, InMemorySearchStore(), InMemoryJobStore()) is None
