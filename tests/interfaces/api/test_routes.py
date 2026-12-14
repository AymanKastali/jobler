"""The API's Search and Jobs endpoints, run against fakes: no Postgres, no network, no models."""

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from ranking_fakes import FakeEmbedder, ScriptedJudge, ScriptedReranker, match_scoring

from jobler.contexts.candidate.profile import Profile
from jobler.contexts.candidate.profile_store import InMemoryProfileStore
from jobler.contexts.job_discovery.in_memory_job_store import InMemoryJobStore
from jobler.contexts.job_discovery.job_store import JobStore, RetrievalQuery, StoredJob
from jobler.contexts.job_discovery.listing import Listing
from jobler.contexts.job_discovery.source_adapter import (
    SourceAdapter,
    SourceFetchError,
    SourceTerms,
)
from jobler.infrastructure.embedder import EmbedderUnavailable, Embedding
from jobler.infrastructure.structured_llm import LlmOutputInvalid, LlmUnavailable
from jobler.interfaces.api.dependencies import (
    get_clock,
    get_job_store,
    get_profile_store,
    get_ranking_services,
    get_source_adapters,
)
from jobler.interfaces.api.routes import router
from jobler.workflows.ranking import RankingServices

type MakeListing = Callable[..., Listing]

NOW = datetime(2026, 12, 14, 10, tzinfo=UTC)
JOB_URL = "https://himalayas.app/companies/acme/jobs/backend-engineer"
PROFILE = Profile(title="Backend Engineer", skills=("Python",))
NO_PROFILE_DETAIL = "Save a Profile before searching: ranking matches Jobs against it."
EMBEDDER_UNAVAILABLE_DETAIL = (
    "The embedding model is unreachable. "
    "Check that Ollama is running and the embedding model is pulled."
)
LLM_UNAVAILABLE_DETAIL = (
    "The model is unreachable. Check that Ollama is running and the model is pulled."
)


@dataclass
class RecordingAdapter:
    """A Source that reports the same Listings for any keywords, and remembers the keywords."""

    source: str
    listings: tuple[Listing, ...] = ()
    keywords_received: list[str] = field(default_factory=list)

    @property
    def terms(self) -> SourceTerms:
        return SourceTerms(source=self.source, max_requests_per_minute=60)

    async def fetch_listings(self, keywords: str) -> tuple[Listing, ...]:
        self.keywords_received.append(keywords)
        return self.listings


@dataclass(frozen=True)
class FailingAdapter:
    """A Source that cannot be reached."""

    source: str

    @property
    def terms(self) -> SourceTerms:
        return SourceTerms(source=self.source, max_requests_per_minute=60)

    async def fetch_listings(self, keywords: str) -> tuple[Listing, ...]:  # noqa: ARG002
        raise SourceFetchError(self.source)


class UnreachableJobStore:
    """A store whose database is down."""

    async def save_listings(
        self,
        listings: Sequence[Listing],  # noqa: ARG002
        seen_at: datetime,  # noqa: ARG002
    ) -> tuple[StoredJob, ...]:
        raise OSError

    async def list_jobs(self, now: datetime) -> tuple[StoredJob, ...]:  # noqa: ARG002
        raise OSError

    async def delete_expired(self, now: datetime, unseen_for: timedelta) -> int:  # noqa: ARG002
        raise OSError

    async def jobs_to_embed(self, model: str, now: datetime) -> tuple[StoredJob, ...]:  # noqa: ARG002
        raise OSError

    async def save_embedding(
        self,
        embedded: StoredJob,  # noqa: ARG002
        model: str,  # noqa: ARG002
        embedding: Embedding,  # noqa: ARG002
    ) -> None:
        raise OSError

    async def retrieve(
        self,
        query: RetrievalQuery,  # noqa: ARG002
        now: datetime,  # noqa: ARG002
        limit: int,  # noqa: ARG002
    ) -> tuple[StoredJob, ...]:
        raise OSError


def ranking_services(
    embedder: FakeEmbedder | None = None, judge: ScriptedJudge | None = None
) -> RankingServices:
    return RankingServices(
        embedder=embedder or FakeEmbedder(),
        reranker=ScriptedReranker(),
        judge=judge or ScriptedJudge(),
        shortlist_size=40,
    )


def saved_profile_store(profile: Profile | None = PROFILE) -> InMemoryProfileStore:
    profile_store = InMemoryProfileStore()
    if profile is not None:
        asyncio.run(profile_store.save(profile))
    return profile_store


def app_with(
    source_adapters: Sequence[SourceAdapter],
    job_store: JobStore,
    profile_store: InMemoryProfileStore | None = None,
    services: RankingServices | None = None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(router)
    chosen_profile_store = profile_store or saved_profile_store()
    chosen_services = services or ranking_services()
    app.dependency_overrides[get_source_adapters] = lambda: source_adapters
    app.dependency_overrides[get_job_store] = lambda: job_store
    app.dependency_overrides[get_profile_store] = lambda: chosen_profile_store
    app.dependency_overrides[get_ranking_services] = lambda: chosen_services
    app.dependency_overrides[get_clock] = lambda: lambda: NOW
    return app


@pytest.fixture
def backend_engineer(make_listing: MakeListing) -> Listing:
    return make_listing(
        source_job_id="backend-engineer",
        location="Remote: Canada, United Kingdom",
        description="<p>Build APIs.</p>",
        url=JOB_URL,
    )


def test_a_search_returns_the_ranked_shortlist(backend_engineer: Listing) -> None:
    adapter = RecordingAdapter("himalayas", (backend_engineer,))
    judge = ScriptedJudge({"Backend Engineer": match_scoring(90)})
    services = ranking_services(judge=judge)
    client = TestClient(app_with([adapter], InMemoryJobStore(), services=services))

    response = client.post("/searches", json={"keywords": "python developer"})

    assert response.status_code == 200
    assert response.json() == {
        "ranked_jobs": [
            {
                "job": {
                    "id": 1,
                    "title": "Backend Engineer",
                    "company": "Acme",
                    "location": "Remote: Canada, United Kingdom",
                    "description": "<p>Build APIs.</p>",
                    "posted_at": "2026-12-01T00:00:00Z",
                    "first_seen_at": "2026-12-14T10:00:00Z",
                    "last_seen_at": "2026-12-14T10:00:00Z",
                    "attributions": [{"source": "himalayas", "url": JOB_URL}],
                },
                "match": match_scoring(90).model_dump(mode="json"),
            }
        ],
        "failed_sources": [],
    }


def test_a_job_whose_answer_never_fit_has_a_null_match(backend_engineer: Listing) -> None:
    adapter = RecordingAdapter("himalayas", (backend_engineer,))
    judge = ScriptedJudge({"Backend Engineer": LlmOutputInvalid("no fit")})
    services = ranking_services(judge=judge)
    client = TestClient(app_with([adapter], InMemoryJobStore(), services=services))

    response = client.post("/searches", json={"keywords": "python developer"})

    assert response.status_code == 200
    [ranked_job] = response.json()["ranked_jobs"]
    assert ranked_job["match"] is None


def test_failed_sources_are_still_named(backend_engineer: Listing) -> None:
    working = RecordingAdapter("himalayas", (backend_engineer,))
    client = TestClient(app_with([FailingAdapter("broken"), working], InMemoryJobStore()))

    response = client.post("/searches", json={"keywords": "python developer"})

    assert response.status_code == 200
    assert response.json()["failed_sources"] == ["broken"]
    assert len(response.json()["ranked_jobs"]) == 1


def test_a_search_without_a_profile_is_a_conflict(backend_engineer: Listing) -> None:
    adapter = RecordingAdapter("himalayas", (backend_engineer,))
    profile_store = saved_profile_store(profile=None)
    client = TestClient(app_with([adapter], InMemoryJobStore(), profile_store=profile_store))

    response = client.post("/searches", json={"keywords": "python developer"})

    assert response.status_code == 409
    assert response.json() == {"detail": NO_PROFILE_DETAIL}
    assert adapter.keywords_received == []


def test_an_unreachable_embedder_is_unavailable(backend_engineer: Listing) -> None:
    adapter = RecordingAdapter("himalayas", (backend_engineer,))
    services = ranking_services(embedder=FakeEmbedder(EmbedderUnavailable("down")))
    client = TestClient(app_with([adapter], InMemoryJobStore(), services=services))

    response = client.post("/searches", json={"keywords": "python developer"})

    assert response.status_code == 503
    assert response.json() == {"detail": EMBEDDER_UNAVAILABLE_DETAIL}


def test_an_unreachable_chat_model_is_unavailable(backend_engineer: Listing) -> None:
    adapter = RecordingAdapter("himalayas", (backend_engineer,))
    services = ranking_services(judge=ScriptedJudge({"Backend Engineer": LlmUnavailable("down")}))
    client = TestClient(app_with([adapter], InMemoryJobStore(), services=services))

    response = client.post("/searches", json={"keywords": "python developer"})

    assert response.status_code == 503
    assert response.json() == {"detail": LLM_UNAVAILABLE_DETAIL}


def test_no_error_detail_echoes_profile_or_job_text(make_listing: MakeListing) -> None:
    secret_listing = make_listing(title="SECRET Engineer", description="SECRET posting")
    adapter = RecordingAdapter("himalayas", (secret_listing,))
    profile_store = saved_profile_store(Profile(title="SECRET title", skills=("Python",)))
    judge = ScriptedJudge({"SECRET Engineer": LlmUnavailable("SECRET")})
    client = TestClient(
        app_with(
            [adapter],
            InMemoryJobStore(),
            profile_store=profile_store,
            services=ranking_services(judge=judge),
        )
    )

    response = client.post("/searches", json={"keywords": "python developer"})

    assert response.status_code == 503
    assert "SECRET" not in response.text


def test_keywords_are_trimmed_before_the_search() -> None:
    adapter = RecordingAdapter("himalayas")
    client = TestClient(app_with([adapter], InMemoryJobStore()))

    client.post("/searches", json={"keywords": "  python developer  "})

    assert adapter.keywords_received == ["python developer"]


@pytest.mark.parametrize("keywords", ["", "   ", "x" * 201])
def test_blank_or_too_long_keywords_are_refused(keywords: str) -> None:
    adapter = RecordingAdapter("himalayas")
    client = TestClient(app_with([adapter], InMemoryJobStore()))

    response = client.post("/searches", json={"keywords": keywords})

    assert response.status_code == 422
    assert adapter.keywords_received == []


def test_list_jobs_returns_every_stored_job(make_listing: MakeListing) -> None:
    job_store = InMemoryJobStore()
    listings = [make_listing(source_job_id=job_id) for job_id in ("a", "b")]
    asyncio.run(job_store.save_listings(listings, NOW))
    client = TestClient(app_with([], job_store))

    response = client.get("/jobs")

    assert response.status_code == 200
    assert [job["id"] for job in response.json()["jobs"]] == [1, 2]


def test_a_store_failure_gives_a_plain_500(backend_engineer: Listing) -> None:
    adapter = RecordingAdapter("himalayas", (backend_engineer,))
    app = app_with([adapter], UnreachableJobStore())
    client = TestClient(app, raise_server_exceptions=False)

    response = client.post("/searches", json={"keywords": "python developer"})

    assert response.status_code == 500
    assert "Traceback" not in response.text


def test_the_handlers_take_the_sources_and_store_the_lifespan_put_on_app_state(
    backend_engineer: Listing,
) -> None:
    app = FastAPI()
    app.include_router(router)
    app.state.source_adapters = (RecordingAdapter("himalayas", (backend_engineer,)),)
    app.state.job_store = InMemoryJobStore()
    app.state.profile_store = saved_profile_store()
    app.state.ranking_services = ranking_services()
    client = TestClient(app)

    search_response = client.post("/searches", json={"keywords": "python developer"})
    response = client.get("/jobs")

    assert search_response.status_code == 200

    [job] = response.json()["jobs"]
    assert job["attributions"] == [{"source": "himalayas", "url": JOB_URL}]
    assert job["first_seen_at"].endswith("Z")
