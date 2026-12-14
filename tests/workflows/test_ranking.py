"""The ranking: embed, retrieve, rerank and judge every live Job against the Profile."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from ranking_fakes import FakeEmbedder, ScriptedJudge, ScriptedReranker, match_scoring

from jobler.contexts.candidate.profile import Profile
from jobler.contexts.candidate.profile_store import InMemoryProfileStore
from jobler.contexts.job_discovery.in_memory_job_store import InMemoryJobStore
from jobler.contexts.job_discovery.listing import Listing
from jobler.contexts.job_discovery.source_adapter import SourceFetchError, SourceTerms
from jobler.infrastructure.embedder import EmbedderUnavailable
from jobler.infrastructure.structured_llm import LlmOutputInvalid, LlmUnavailable
from jobler.workflows.ranking import (
    NoProfileSaved,
    RankedJob,
    RankingServices,
    rank_jobs,
    search_and_rank,
)

type MakeListing = Callable[..., Listing]

NOW = datetime(2026, 12, 14, 10, tzinfo=UTC)
PROFILE = Profile(title="Backend Engineer", skills=("Python",))
TITLES = ("Python Developer", "Python Lead", "Python Intern")


def clock() -> datetime:
    return NOW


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


def titles_of(ranked_jobs: tuple[RankedJob, ...]) -> list[str]:
    return [ranked.stored_job.job.title for ranked in ranked_jobs]


@pytest.fixture
async def job_store(make_listing: MakeListing) -> InMemoryJobStore:
    store = InMemoryJobStore()
    listings = [make_listing(source_job_id=title, title=title) for title in TITLES]
    await store.save_listings(listings, NOW)
    return store


async def test_jobs_are_ordered_by_match_score(job_store: InMemoryJobStore) -> None:
    judge = ScriptedJudge(
        {
            "Python Developer": match_scoring(60),
            "Python Lead": match_scoring(90),
            "Python Intern": match_scoring(30),
        }
    )

    ranked = await rank_jobs(PROFILE, job_store, services(judge=judge), clock)

    assert titles_of(ranked) == ["Python Lead", "Python Developer", "Python Intern"]
    assert ranked[0].match == match_scoring(90)


async def test_ties_keep_the_rerank_order(job_store: InMemoryJobStore) -> None:
    reranker = ScriptedReranker({"Intern": 3, "Lead": 2, "Developer": 1})
    judge = ScriptedJudge({title: match_scoring(70) for title in TITLES})

    ranked = await rank_jobs(PROFILE, job_store, services(reranker=reranker, judge=judge), clock)

    assert titles_of(ranked) == ["Python Intern", "Python Lead", "Python Developer"]


async def test_the_reranker_picks_the_shortlist(job_store: InMemoryJobStore) -> None:
    reranker = ScriptedReranker({"Intern": 3, "Lead": 2, "Developer": 1})
    judge = ScriptedJudge()

    ranked = await rank_jobs(
        PROFILE, job_store, services(reranker=reranker, judge=judge, shortlist_size=2), clock
    )

    assert set(judge.judged_titles) == {"Python Intern", "Python Lead"}
    assert len(ranked) == 2


async def test_fewer_jobs_than_the_shortlist_are_all_judged(job_store: InMemoryJobStore) -> None:
    judge = ScriptedJudge()

    ranked = await rank_jobs(PROFILE, job_store, services(judge=judge, shortlist_size=40), clock)

    assert sorted(judge.judged_titles) == sorted(TITLES)
    assert len(ranked) == 3


async def test_a_second_ranking_embeds_nothing(job_store: InMemoryJobStore) -> None:
    embedder = FakeEmbedder()
    ranking_services = services(embedder=embedder)

    await rank_jobs(PROFILE, job_store, ranking_services, clock)
    embedded_after_first_ranking = len(embedder.embedded_texts)
    await rank_jobs(PROFILE, job_store, ranking_services, clock)

    assert embedded_after_first_ranking == 3
    assert len(embedder.embedded_texts) == embedded_after_first_ranking


async def test_an_invalid_judge_answer_leaves_that_job_without_a_match(
    job_store: InMemoryJobStore,
) -> None:
    judge = ScriptedJudge(
        {
            "Python Developer": match_scoring(60),
            "Python Lead": LlmOutputInvalid("no fit"),
            "Python Intern": match_scoring(30),
        }
    )

    ranked = await rank_jobs(PROFILE, job_store, services(judge=judge), clock)

    assert titles_of(ranked) == ["Python Developer", "Python Intern", "Python Lead"]
    assert ranked[-1].match is None
    assert ranked[0].match == match_scoring(60)


async def test_an_unreachable_chat_model_stops_the_ranking(job_store: InMemoryJobStore) -> None:
    judge = ScriptedJudge({"Python Developer": LlmUnavailable("down")})

    with pytest.raises(LlmUnavailable):
        await rank_jobs(PROFILE, job_store, services(judge=judge), clock)


async def test_an_unreachable_embedder_stops_the_ranking(job_store: InMemoryJobStore) -> None:
    embedder = FakeEmbedder(EmbedderUnavailable("down"))

    with pytest.raises(EmbedderUnavailable):
        await rank_jobs(PROFILE, job_store, services(embedder=embedder), clock)


async def test_an_empty_store_ranks_nothing() -> None:
    judge = ScriptedJudge()

    ranked = await rank_jobs(PROFILE, InMemoryJobStore(), services(judge=judge), clock)

    assert ranked == ()
    assert judge.judged_titles == []


@dataclass
class RecordingAdapter:
    """A Source that records each fetch and reports its Listings, or fails."""

    source: str
    listings: tuple[Listing, ...] = ()
    fails: bool = False
    fetch_count: int = 0

    @property
    def terms(self) -> SourceTerms:
        return SourceTerms(source=self.source, max_requests_per_minute=60)

    async def fetch_listings(self, keywords: str) -> tuple[Listing, ...]:  # noqa: ARG002
        self.fetch_count += 1
        if self.fails:
            raise SourceFetchError(self.source)
        return self.listings


async def saved_profile_store() -> InMemoryProfileStore:
    profile_store = InMemoryProfileStore()
    await profile_store.save(PROFILE)
    return profile_store


async def test_search_without_a_profile_fails_before_any_source_is_called() -> None:
    adapter = RecordingAdapter("himalayas")

    with pytest.raises(NoProfileSaved):
        await search_and_rank(
            "python", InMemoryProfileStore(), [adapter], InMemoryJobStore(), services(), clock
        )

    assert adapter.fetch_count == 0


async def test_jobs_from_an_earlier_search_are_ranked_too(make_listing: MakeListing) -> None:
    job_store = InMemoryJobStore()
    await job_store.save_listings([make_listing(source_job_id="lead", title="Python Lead")], NOW)
    adapter = RecordingAdapter(
        "himalayas", (make_listing(source_job_id="developer", title="Python Developer"),)
    )

    result = await search_and_rank(
        "python", await saved_profile_store(), [adapter], job_store, services(), clock
    )

    assert sorted(titles_of(result.ranked_jobs)) == ["Python Developer", "Python Lead"]


async def test_failed_sources_are_kept() -> None:
    adapter = RecordingAdapter("himalayas", fails=True)

    result = await search_and_rank(
        "python", await saved_profile_store(), [adapter], InMemoryJobStore(), services(), clock
    )

    assert result.failed_sources == ("himalayas",)
    assert result.ranked_jobs == ()
