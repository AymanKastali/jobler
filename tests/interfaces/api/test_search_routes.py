"""The Search endpoints, run against a fake runner and in-memory stores."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from ranking_fakes import match_scoring
from search_fakes import create_running_search

from jobler.contexts.job_discovery.filters import Filters, MinimumSalary
from jobler.contexts.job_discovery.in_memory_job_store import InMemoryJobStore
from jobler.contexts.job_discovery.in_memory_search_store import InMemorySearchStore
from jobler.contexts.job_discovery.listing import Listing
from jobler.contexts.job_discovery.query_plan import QueryPlan
from jobler.contexts.job_discovery.search_store import (
    InterruptionReason,
    SearchAlreadyRunning,
    SearchAttempt,
    SearchLocked,
)
from jobler.contexts.job_discovery.source_adapter import SourceQuery
from jobler.interfaces.api.dependencies import (
    get_job_store,
    get_search_event_broker,
    get_search_runner,
    get_search_store,
    get_strong_match_score,
)
from jobler.interfaces.api.search_routes import search_router
from jobler.interfaces.api.validation_errors import refuse_without_echoing_input
from jobler.workflows.search_events import (
    JobJudged,
    SearchEvent,
    SearchEventBroker,
    SearchInterrupted,
    SourceFetched,
)
from jobler.workflows.search_runner import (
    NoProfileSaved,
    SearchAlreadyCompleted,
    SearchNotFound,
    SearchNotResumable,
    UnknownSources,
)

type MakeListing = Callable[..., Listing]

STARTED_AT = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
NO_FILTERS = Filters()
UNECHOED_TEXT = "unechoed-sentinel-4b2e"  # A text no response may repeat.


@dataclass
class FakeSearchRunner:
    """Records starts and resumes, and raises the scripted error instead when there is one."""

    next_search_id: int = 7
    failure: Exception | None = None
    started_with: list[Filters] = field(default_factory=list)
    resumed: list[int] = field(default_factory=list)

    async def start(self, filters: Filters) -> int:
        self._fail_if_scripted()
        self.started_with.append(filters)
        return self.next_search_id

    async def resume(self, search_id: int) -> None:
        self._fail_if_scripted()
        self.resumed.append(search_id)

    async def interrupt_orphans(self) -> None: ...

    async def shutdown(self) -> None: ...

    def _fail_if_scripted(self) -> None:
        if self.failure is not None:
            raise self.failure


class AnnouncingBroker(SearchEventBroker):
    """A broker that says when a subscriber has joined, so a test publishes only after it."""

    def __init__(self) -> None:
        super().__init__()
        self.has_subscriber = asyncio.Event()

    def subscribe(self, search_id: int) -> AbstractAsyncContextManager[AsyncIterator[SearchEvent]]:
        return self._announced_subscription(search_id)

    @asynccontextmanager
    async def _announced_subscription(
        self, search_id: int
    ) -> AsyncIterator[AsyncIterator[SearchEvent]]:
        async with super().subscribe(search_id) as events:
            self.has_subscriber.set()
            yield events


@dataclass
class Api:
    client: TestClient
    runner: FakeSearchRunner
    search_store: InMemorySearchStore
    job_store: InMemoryJobStore
    broker: SearchEventBroker


def api(runner: FakeSearchRunner | None = None, broker: SearchEventBroker | None = None) -> Api:
    chosen_runner = runner or FakeSearchRunner()
    search_store, job_store = InMemorySearchStore(), InMemoryJobStore()
    chosen_broker = broker or SearchEventBroker()
    app = FastAPI()
    app.include_router(search_router)
    app.add_exception_handler(RequestValidationError, refuse_without_echoing_input)
    app.dependency_overrides[get_search_runner] = lambda: chosen_runner
    app.dependency_overrides[get_search_store] = lambda: search_store
    app.dependency_overrides[get_job_store] = lambda: job_store
    app.dependency_overrides[get_search_event_broker] = lambda: chosen_broker
    app.dependency_overrides[get_strong_match_score] = lambda: 60
    return Api(TestClient(app), chosen_runner, search_store, job_store, chosen_broker)


def create_search(
    test_api: Api, filters: Filters = NO_FILTERS, started_at: datetime = STARTED_AT
) -> int:
    return asyncio.run(
        create_running_search(
            test_api.search_store, filters, remote_excluded_by_profile=False, started_at=started_at
        )
    )


def event_names(stream_text: str) -> list[str]:
    return [
        line.removeprefix("event: ")
        for line in stream_text.splitlines()
        if line.startswith("event: ")
    ]


def test_starting_a_search_accepts_it_and_names_where_it_lives() -> None:
    test_api = api()

    response = test_api.client.post("/searches", json={"filters": {"countries": ["de"]}})

    assert response.status_code == 202
    assert response.json() == {"search_id": 7}
    assert response.headers["location"] == "/searches/7"
    assert test_api.runner.started_with == [Filters(countries=("DE",))]


def test_an_empty_body_starts_a_search_with_no_filters() -> None:
    test_api = api()

    response = test_api.client.post("/searches", json={})

    assert response.status_code == 202
    assert test_api.runner.started_with == [Filters()]


def test_invalid_filters_are_refused_without_echoing_them() -> None:
    test_api = api()

    response = test_api.client.post(
        "/searches", json={"filters": {"colour": UNECHOED_TEXT, "min_match_score": 101}}
    )

    assert response.status_code == 422
    assert UNECHOED_TEXT not in response.text
    assert test_api.runner.started_with == []


def test_starting_without_a_profile_is_a_conflict() -> None:
    test_api = api(FakeSearchRunner(failure=NoProfileSaved(UNECHOED_TEXT)))

    response = test_api.client.post("/searches", json={})

    assert response.status_code == 409
    assert response.json() == {
        "detail": "Save a Profile before searching: Searches rank Jobs against it."
    }


def test_starting_while_a_search_runs_is_a_conflict_naming_it() -> None:
    test_api = api(FakeSearchRunner(failure=SearchAlreadyRunning(3)))

    response = test_api.client.post("/searches", json={})

    assert response.status_code == 409
    assert response.json()["detail"]["running_search_id"] == 3


def test_searches_are_listed_newest_first_with_their_strong_match_counts(
    make_listing: MakeListing,
) -> None:
    test_api = api()
    older = create_search(test_api)
    asyncio.run(test_api.search_store.mark_completed(older, STARTED_AT + timedelta(minutes=5)))
    newer = create_search(test_api, started_at=STARTED_AT + timedelta(hours=1))
    [stored] = asyncio.run(test_api.job_store.save_listings([make_listing()], STARTED_AT))
    asyncio.run(test_api.search_store.save_match(newer, stored.id, match_scoring(80), 1))

    response = test_api.client.get("/searches")

    assert response.status_code == 200
    summaries = response.json()
    assert [summary["id"] for summary in summaries] == [newer, older]
    assert summaries[0] == {
        "id": newer,
        "status": "running",
        "interruption_reason": None,
        "filters": Filters().model_dump(mode="json"),
        "started_at": "2026-12-14T10:00:00Z",
        "finished_at": None,
        "strong_match_count": 1,
    }
    assert summaries[1]["status"] == "completed"


def test_get_search_carries_is_new_salary_unverified_and_remote_excluded_by_profile(
    make_listing: MakeListing,
) -> None:
    test_api = api()
    floor = MinimumSalary(amount=Decimal(50000), currency="EUR")
    search_id = asyncio.run(
        create_running_search(
            test_api.search_store,
            Filters(min_salary=floor),
            remote_excluded_by_profile=True,
            started_at=STARTED_AT,
        )
    )
    attempt = SearchAttempt(
        query_plan=QueryPlan(titles=("Backend Engineer",)),
        queries=(SourceQuery(("Backend Engineer",)),),
        used_fallback_plan=False,
    )
    asyncio.run(test_api.search_store.record_attempt(search_id, 1, attempt))
    [stored] = asyncio.run(test_api.job_store.save_listings([make_listing()], STARTED_AT))
    asyncio.run(test_api.search_store.save_match(search_id, stored.id, match_scoring(80), 1))

    response = test_api.client.get(f"/searches/{search_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["remote_excluded_by_profile"] is True
    assert body["attempts"] == [attempt.model_dump(mode="json")]
    [ranked_job] = body["ranked_jobs"]
    assert ranked_job["job"]["id"] == stored.id
    assert ranked_job["match"] == match_scoring(80).model_dump(mode="json")
    assert ranked_job["is_new"] is True
    assert ranked_job["salary_unverified"] is True


def test_an_unknown_search_is_not_found() -> None:
    test_api = api()

    assert test_api.client.get("/searches/404").status_code == 404
    assert test_api.client.get("/searches/404/events").status_code == 404


def test_events_of_a_completed_search_are_snapshot_then_search_completed() -> None:
    test_api = api()
    search_id = create_search(test_api)
    asyncio.run(test_api.search_store.mark_completed(search_id, STARTED_AT))

    response = test_api.client.get(f"/searches/{search_id}/events")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert event_names(response.text) == ["snapshot", "search_completed"]


def test_events_of_an_interrupted_search_end_with_its_reason() -> None:
    test_api = api()
    search_id = create_search(test_api)
    asyncio.run(test_api.search_store.mark_interrupted(search_id, InterruptionReason.RESTARTED))

    response = test_api.client.get(f"/searches/{search_id}/events")

    assert event_names(response.text) == ["snapshot", "search_interrupted"]
    assert '"reason":"restarted"' in response.text.replace(" ", "")


def test_events_of_a_running_search_relay_what_the_broker_publishes() -> None:
    broker = AnnouncingBroker()
    test_api = api(broker=broker)
    search_id = create_search(test_api)

    async def publish_once_subscribed() -> None:
        await broker.has_subscriber.wait()
        broker.publish(search_id, SourceFetched(source="himalayas", attempt=1, listing_count=4))
        broker.publish(search_id, JobJudged(job_id=1, match=None))
        broker.publish(search_id, SearchInterrupted(InterruptionReason.MODEL_UNREACHABLE))

    with test_api.client as client:
        client.portal.start_task_soon(publish_once_subscribed)
        response = client.get(f"/searches/{search_id}/events")

    assert event_names(response.text) == [
        "snapshot",
        "source_fetched",
        "job_judged",
        "search_interrupted",
    ]


def test_resuming_a_search_accepts_it() -> None:
    test_api = api()

    response = test_api.client.post("/searches/5/resume")

    assert response.status_code == 202
    assert test_api.runner.resumed == [5]


@pytest.mark.parametrize(
    ("failure", "status_code"),
    [
        (SearchNotFound(UNECHOED_TEXT), 404),
        (SearchAlreadyCompleted(UNECHOED_TEXT), 409),
        (SearchAlreadyRunning(3), 409),
        (SearchLocked(UNECHOED_TEXT), 409),
        (SearchNotResumable(UNECHOED_TEXT), 409),
    ],
)
def test_a_resume_that_cannot_run_is_refused(failure: Exception, status_code: int) -> None:
    test_api = api(FakeSearchRunner(failure=failure))

    response = test_api.client.post("/searches/5/resume")

    assert response.status_code == status_code
    assert UNECHOED_TEXT not in response.text


def test_a_sources_filter_naming_an_unknown_source_is_refused_with_the_known_ones() -> None:
    test_api = api(FakeSearchRunner(failure=UnknownSources(("himalayas",))))

    response = test_api.client.post("/searches", json={"filters": {"sources": [UNECHOED_TEXT]}})

    assert response.status_code == 422
    assert response.json()["detail"]["known_sources"] == ["himalayas"]
    assert UNECHOED_TEXT not in response.text


def test_no_error_detail_echoes_profile_or_job_text() -> None:
    for failure in (NoProfileSaved(UNECHOED_TEXT), SearchAlreadyRunning(3)):
        test_api = api(FakeSearchRunner(failure=failure))

        response = test_api.client.post("/searches", json={})

        assert UNECHOED_TEXT not in response.text
