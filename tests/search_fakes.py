"""Fakes for the search graph: a scripted planner, counting Sources and the services they form."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from ranking_fakes import FakeEmbedder, ScriptedReranker, match_scoring

from jobler.contexts.candidate.profile import Profile
from jobler.contexts.job_discovery.filters import Filters
from jobler.contexts.job_discovery.in_memory_job_store import InMemoryJobStore
from jobler.contexts.job_discovery.in_memory_search_store import InMemorySearchStore
from jobler.contexts.job_discovery.job import Job
from jobler.contexts.job_discovery.job_store import JobStore
from jobler.contexts.job_discovery.listing import Listing, Workplace
from jobler.contexts.job_discovery.query_plan import QueryPlan
from jobler.contexts.job_discovery.search_store import SearchStore
from jobler.contexts.job_discovery.source_adapter import (
    SourceAdapter,
    SourceFetchError,
    SourceQuery,
    SourceTerms,
)
from jobler.contexts.matching.judge import Judge
from jobler.contexts.matching.match import Match
from jobler.workflows.ranking import RankingServices
from jobler.workflows.search_graph import SearchLimits, SearchServices

NOW = datetime(2026, 12, 14, 10, tzinfo=UTC)


async def create_running_search(
    search_store: SearchStore,
    filters: Filters,
    *,
    remote_excluded_by_profile: bool,
    started_at: datetime,
) -> int:
    """A new running Search with its run lock free, as a runner that stopped would leave it."""
    async with search_store.create_holding_run_lock(
        filters, remote_excluded_by_profile=remote_excluded_by_profile, started_at=started_at
    ) as search_id:
        return search_id


# A sentence that appears only in the Profile, so a test can show it never leaves the core.
PROFILE_SENTINEL = "Synthetic-summary-sentinel-7c1f"
PROFILE = Profile(title="Backend Engineer", skills=("Python",), summary=PROFILE_SENTINEL)
FIRST_PLAN = QueryPlan(titles=("Backend Engineer", "API Engineer"), keywords=("Python",))
WIDER_PLAN = QueryPlan(titles=("Software Engineer",))
WIDEST_PLAN = QueryPlan(titles=("Developer",))


def synthetic_listing(source: str, job_id: str, title: str) -> Listing:
    return Listing(
        source=source,
        source_job_id=job_id,
        title=title,
        company="Acme",
        location="Remote",
        description="Build APIs.",
        url=f"https://example.com/jobs/{job_id}",
        workplace=Workplace.REMOTE,
        posted_at=datetime(2026, 12, 1, tzinfo=UTC),
    )


@dataclass
class ScriptedQueryPlanner:
    """Answers plan, then each broaden, from a script of plans or errors; records its calls."""

    plans: list[QueryPlan | Exception] = field(default_factory=lambda: [FIRST_PLAN])
    broadened_plans: list[QueryPlan | Exception] = field(
        default_factory=lambda: [WIDER_PLAN, WIDEST_PLAN]
    )
    plan_calls: int = 0
    broaden_calls: list[tuple[tuple[QueryPlan, ...], int]] = field(default_factory=list)

    async def plan(self, profile: Profile, filters: Filters) -> QueryPlan:  # noqa: ARG002 - the Protocol's signature
        outcome = self.plans[min(self.plan_calls, len(self.plans) - 1)]
        self.plan_calls += 1
        return _answer(outcome)

    async def broaden(
        self,
        profile: Profile,  # noqa: ARG002 - the Protocol's signature
        filters: Filters,  # noqa: ARG002
        tried_plans: Sequence[QueryPlan],
        strong_match_count: int,
    ) -> QueryPlan:
        call_number = len(self.broaden_calls)
        self.broaden_calls.append((tuple(tried_plans), strong_match_count))
        outcome = self.broadened_plans[min(call_number, len(self.broadened_plans) - 1)]
        return _answer(outcome)


def _answer(outcome: QueryPlan | Exception) -> QueryPlan:
    if isinstance(outcome, Exception):
        raise outcome
    return outcome


@dataclass
class CountingSourceAdapter:
    """Reports jobs_per_query Listings per query, titled after its terms; counts fetches."""

    source: str = "himalayas"
    jobs_per_query: int = 3
    workplaces: frozenset[Workplace] = frozenset(Workplace)
    fetch_counts: Counter[SourceQuery] = field(default_factory=Counter)

    @property
    def terms(self) -> SourceTerms:
        return SourceTerms(source=self.source, max_requests_per_minute=60)

    @property
    def listed_workplaces(self) -> frozenset[Workplace]:
        return self.workplaces

    async def fetch_listings(self, query: SourceQuery) -> tuple[Listing, ...]:
        self.fetch_counts[query] += 1
        query_text = " ".join(query.terms)
        return tuple(
            synthetic_listing(self.source, f"{query_text} #{number}", f"{query_text} #{number}")
            for number in range(self.jobs_per_query)
        )


@dataclass(frozen=True)
class FailingSourceAdapter:
    source: str = "broken"

    @property
    def terms(self) -> SourceTerms:
        return SourceTerms(source=self.source, max_requests_per_minute=60)

    @property
    def listed_workplaces(self) -> frozenset[Workplace]:
        return frozenset(Workplace)

    async def fetch_listings(self, query: SourceQuery) -> tuple[Listing, ...]:  # noqa: ARG002
        raise SourceFetchError(self.source)


@dataclass
class ConstantJudge:
    """Scores every Job the same, or raises the scripted errors first; counts its calls."""

    score: int = 70
    errors_before_answering: list[Exception] = field(default_factory=list)
    judged_job_titles: list[str] = field(default_factory=list)

    async def judge(self, profile: Profile, job: Job) -> Match:  # noqa: ARG002
        if self.errors_before_answering:
            raise self.errors_before_answering.pop(0)
        self.judged_job_titles.append(job.title)
        return match_scoring(self.score)


def limits(**overrides: int) -> SearchLimits:
    defaults = {
        "strong_match_score": 60,
        "enough_strong_matches": 10,
        "max_attempts": 3,
        "max_queries_per_attempt": 5,
    }
    return SearchLimits(**(defaults | overrides))


def search_services(  # noqa: PLR0913 - every collaborator may be overridden by a test
    *,
    source_adapters: Sequence[SourceAdapter] | None = None,
    planner: ScriptedQueryPlanner | None = None,
    judge: Judge | None = None,
    job_store: JobStore | None = None,
    search_store: SearchStore | None = None,
    search_limits: SearchLimits | None = None,
) -> SearchServices:
    return SearchServices(
        source_adapters=tuple(source_adapters or (CountingSourceAdapter(),)),
        job_store=job_store or InMemoryJobStore(),
        search_store=search_store or InMemorySearchStore(),
        query_planner=planner or ScriptedQueryPlanner(),
        ranking=RankingServices(
            embedder=FakeEmbedder(),
            reranker=ScriptedReranker(),
            judge=judge or ConstantJudge(),
            shortlist_size=40,
        ),
        clock=lambda: NOW,
        limits=search_limits or limits(),
    )
