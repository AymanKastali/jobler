"""The ranking: embed, retrieve and rerank every live Job into the Shortlist; judge each one."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest
from ranking_fakes import FakeEmbedder, ScriptedJudge, ScriptedReranker, match_scoring

from jobler.contexts.candidate.profile import Profile
from jobler.contexts.job_discovery.filters import RetrievalFilters
from jobler.contexts.job_discovery.in_memory_job_store import InMemoryJobStore
from jobler.contexts.job_discovery.job_store import RetrievalQuery, StoredJob
from jobler.contexts.job_discovery.listing import Listing, Workplace
from jobler.infrastructure.embedder import EmbedderUnavailable
from jobler.infrastructure.structured_llm import LlmOutputInvalid, LlmUnavailable
from jobler.workflows.ranking import RankingServices, judge_job, shortlist_jobs

type MakeListing = Callable[..., Listing]

NOW = datetime(2026, 12, 14, 10, tzinfo=UTC)
PROFILE = Profile(title="Backend Engineer", skills=("Python",))
TITLES = ("Python Developer", "Python Lead", "Python Intern")
NO_FILTERS = RetrievalFilters()


def services(
    embedder: FakeEmbedder | None = None,
    reranker: ScriptedReranker | None = None,
    judge: ScriptedJudge | None = None,
    shortlist_size: int = 40,
) -> RankingServices:
    return RankingServices(
        embedder=embedder or FakeEmbedder(),
        reranker=reranker or ScriptedReranker(),
        judge=judge or ScriptedJudge(),
        shortlist_size=shortlist_size,
    )


def titles_of(stored_jobs: Sequence[StoredJob]) -> list[str]:
    return [stored.job.title for stored in stored_jobs]


@dataclass
class RecordingJobStore(InMemoryJobStore):
    """The in-memory store, recording every retrieval query it is given."""

    queries: list[RetrievalQuery] = field(default_factory=list)

    def __post_init__(self) -> None:
        super().__init__()

    async def retrieve(
        self, query: RetrievalQuery, now: datetime, limit: int
    ) -> tuple[StoredJob, ...]:
        self.queries.append(query)
        return await super().retrieve(query, now, limit)


@pytest.fixture
async def job_store(make_listing: MakeListing) -> RecordingJobStore:
    store = RecordingJobStore()
    listings = [make_listing(source_job_id=title, title=title) for title in TITLES]
    await store.save_listings(listings, NOW)
    return store


async def test_the_reranker_orders_and_cuts_the_shortlist(job_store: RecordingJobStore) -> None:
    reranker = ScriptedReranker({"Intern": 3, "Lead": 2, "Developer": 1})

    shortlist = await shortlist_jobs(
        PROFILE, (), NO_FILTERS, job_store, services(reranker=reranker, shortlist_size=2), NOW
    )

    assert titles_of(shortlist) == ["Python Intern", "Python Lead"]


async def test_fewer_jobs_than_the_shortlist_are_all_kept(job_store: RecordingJobStore) -> None:
    shortlist = await shortlist_jobs(PROFILE, (), NO_FILTERS, job_store, services(), NOW)

    assert sorted(titles_of(shortlist)) == sorted(TITLES)


async def test_a_second_shortlist_embeds_nothing(job_store: RecordingJobStore) -> None:
    embedder = FakeEmbedder()
    ranking_services = services(embedder=embedder)

    await shortlist_jobs(PROFILE, (), NO_FILTERS, job_store, ranking_services, NOW)
    embedded_after_first_ranking = len(embedder.embedded_texts)
    await shortlist_jobs(PROFILE, (), NO_FILTERS, job_store, ranking_services, NOW)

    assert embedded_after_first_ranking == 3
    assert len(embedder.embedded_texts) == embedded_after_first_ranking


async def test_an_empty_store_shortlists_nothing() -> None:
    shortlist = await shortlist_jobs(PROFILE, (), NO_FILTERS, InMemoryJobStore(), services(), NOW)

    assert shortlist == ()


async def test_an_unreachable_embedder_stops_the_ranking(job_store: RecordingJobStore) -> None:
    embedder = FakeEmbedder(EmbedderUnavailable("down"))

    with pytest.raises(EmbedderUnavailable):
        await shortlist_jobs(PROFILE, (), NO_FILTERS, job_store, services(embedder=embedder), NOW)


async def test_plan_terms_widen_the_keyword_arm(job_store: RecordingJobStore) -> None:
    await shortlist_jobs(PROFILE, ("API Engineer",), NO_FILTERS, job_store, services(), NOW)

    [query] = job_store.queries
    assert query.keyword_phrases == ("Backend Engineer", "Python", "API Engineer")


async def test_a_plan_term_repeating_a_skill_in_another_case_is_sent_once(
    job_store: RecordingJobStore,
) -> None:
    await shortlist_jobs(
        PROFILE, ("python", "API Engineer"), NO_FILTERS, job_store, services(), NOW
    )

    [query] = job_store.queries
    assert query.keyword_phrases == ("Backend Engineer", "Python", "API Engineer")


async def test_filters_reach_retrieval(
    job_store: RecordingJobStore, make_listing: MakeListing
) -> None:
    await job_store.save_listings(
        [make_listing(source_job_id="hybrid", title="Python Hybrid", workplace=Workplace.HYBRID)],
        NOW,
    )
    hybrid_only = RetrievalFilters(workplaces=frozenset({Workplace.HYBRID}))

    shortlist = await shortlist_jobs(PROFILE, (), hybrid_only, job_store, services(), NOW)

    assert job_store.queries[0].filters == hybrid_only
    assert titles_of(shortlist) == ["Python Hybrid"]


async def test_judge_job_returns_the_judges_match(job_store: RecordingJobStore) -> None:
    [stored, *_] = await job_store.list_jobs(NOW)
    judge = ScriptedJudge({stored.job.title: match_scoring(80)})

    assert await judge_job(PROFILE, stored, judge) == match_scoring(80)


async def test_judge_job_returns_none_for_an_answer_that_never_fits(
    job_store: RecordingJobStore,
) -> None:
    [stored, *_] = await job_store.list_jobs(NOW)
    judge = ScriptedJudge({stored.job.title: LlmOutputInvalid("no fit")})

    assert await judge_job(PROFILE, stored, judge) is None


async def test_judge_job_lets_an_unreachable_model_stop_the_search(
    job_store: RecordingJobStore,
) -> None:
    [stored, *_] = await job_store.list_jobs(NOW)
    judge = ScriptedJudge({stored.job.title: LlmUnavailable("down")})

    with pytest.raises(LlmUnavailable):
        await judge_job(PROFILE, stored, judge)
