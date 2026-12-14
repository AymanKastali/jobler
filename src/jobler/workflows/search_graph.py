"""The search graph: plan, fetch, rank and judge, broadening until there are enough Strong Matches.

    plan_queries → fetch_and_store → rank → judge → finish
                         ▲                     │ too few Strong Matches, attempts left
                         └────── broaden ◄─────┘ (finish when it finds no new query)

Each node is a plain async function over a small, serialisable SearchState: IDs, plans and
Matches, never Job texts or vectors, which nodes read from the stores. Every node's writes are
idempotent, so a node that runs again after a crash repeats no visible effect. The library that
runs and checkpoints the graph sees only the WorkflowDefinition built at the end.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict

from jobler.contexts.candidate.profile import Profile
from jobler.contexts.job_discovery.filters import (
    Filters,
    admitted_workplaces,
    retrieval_filters,
)
from jobler.contexts.job_discovery.job_store import JobStore
from jobler.contexts.job_discovery.query_plan import (
    QueryPlan,
    build_queries,
    fallback_plan,
    plan_terms,
)
from jobler.contexts.job_discovery.query_planner import QueryPlanner
from jobler.contexts.job_discovery.search_store import PlannedAttempt, SearchMatch, SearchStore
from jobler.contexts.job_discovery.source_adapter import SourceAdapter, SourceQuery, source_key
from jobler.infrastructure.database import STORE_UNREACHABLE_ERRORS
from jobler.infrastructure.embedder import EmbedderUnavailable
from jobler.infrastructure.structured_llm import LlmOutputInvalid, LlmUnavailable
from jobler.infrastructure.workflow_runner import (
    WORKFLOW_FINISHED,
    WorkflowDefinition,
    WorkflowStep,
)
from jobler.workflows.clock import Clock
from jobler.workflows.ranking import RankingServices, judge_job, shortlist_jobs
from jobler.workflows.search import FetchResult, delete_expired_jobs, fetch_and_store_listings
from jobler.workflows.search_events import (
    AttemptStarted,
    Broadening,
    EmitSearchEvent,
    JobJudged,
    JobsRanked,
    SourceFailed,
    SourceFetched,
)

# Errors that may pass if the step is tried again: an unreachable model or database.
TRANSIENT_ERRORS: tuple[type[Exception], ...] = (
    LlmUnavailable,
    EmbedderUnavailable,
    *STORE_UNREACHABLE_ERRORS,
)

_FIRST_ATTEMPT = 1

type SearchNode = Callable[[SearchState, SearchServices, EmitSearchEvent], Awaitable[SearchState]]
type _BoundNode = Callable[[SearchState, EmitSearchEvent], Awaitable[SearchState]]
type _NextStepChooser = Callable[[SearchState], str]


@dataclass(frozen=True)
class SearchLimits:
    """When a Match is strong, how many are enough, and how far a Search may broaden."""

    strong_match_score: int
    enough_strong_matches: int
    max_attempts: int
    max_queries_per_attempt: int


@dataclass(frozen=True)
class SearchServices:
    """Everything the search graph's nodes work with, built once at startup."""

    source_adapters: tuple[SourceAdapter, ...]
    job_store: JobStore
    search_store: SearchStore
    query_planner: QueryPlanner
    ranking: RankingServices
    clock: Clock
    limits: SearchLimits


class SearchState(BaseModel):
    """What the graph carries from node to node, and what each checkpoint holds.

    The Profile is the snapshot taken when the Search started, so a resumed Search keeps its
    results consistent. The attempt number is the number of Query Plans so far.
    """

    model_config = ConfigDict(frozen=True)

    search_id: int
    profile: Profile
    filters: Filters
    query_plans: tuple[QueryPlan, ...] = ()
    current_queries: tuple[SourceQuery, ...] = ()
    tried_queries: tuple[SourceQuery, ...] = ()
    shortlist_job_ids: tuple[int, ...] = ()
    judged_jobs: tuple[SearchMatch, ...] = ()  # One per Job, the latest Match winning.
    has_new_queries: bool = True

    @property
    def attempt(self) -> int:
        return len(self.query_plans)


def search_workflow(services: SearchServices) -> WorkflowDefinition[SearchState]:
    """The search graph as a workflow, its nodes bound to the services."""

    def bound(node: SearchNode) -> _BoundNode:
        async def action(state: SearchState, emit: EmitSearchEvent) -> SearchState:
            return await node(state, services, emit)

        return action

    def choose_after_judging(state: SearchState) -> str:
        return after_judging(state, services.limits, services.source_adapters)

    steps = (
        _step("plan_queries", bound(plan_queries), "fetch_and_store"),
        _step("fetch_and_store", bound(fetch_and_store), "rank"),
        _step("rank", bound(rank), "judge"),
        _step("judge", bound(judge), choose_after_judging),
        _step("broaden", bound(broaden), after_broadening),
        _step("finish", bound(finish), WORKFLOW_FINISHED),
    )
    return WorkflowDefinition(state_type=SearchState, steps=steps)


def _step(
    name: str, action: _BoundNode, next_step: str | _NextStepChooser
) -> WorkflowStep[SearchState]:
    # Every node reads or writes a store, and several call a model, so each may retry both.
    return WorkflowStep(name=name, action=action, next_step=next_step, retry_on=TRANSIENT_ERRORS)


async def plan_queries(
    state: SearchState, services: SearchServices, emit: EmitSearchEvent
) -> SearchState:
    """Plan the first attempt's queries from the Profile, or fall back to its title."""
    planning = services.query_planner.plan(state.profile, state.filters)
    plan, used_fallback_plan = await _planned_or_fallback(planning, state.profile)
    queries = build_queries(plan, services.limits.max_queries_per_attempt)
    attempt = PlannedAttempt(
        query_plan=plan, queries=queries, used_fallback_plan=used_fallback_plan
    )
    return await _start_attempt(state, services, emit, attempt)


async def _planned_or_fallback(
    planning: Awaitable[QueryPlan], profile: Profile
) -> tuple[QueryPlan, bool]:
    """The planner's plan, or the fallback plan when its answer never fit; and which it was."""
    try:
        plan = await planning
    except LlmOutputInvalid:
        return fallback_plan(profile), True
    return plan, False


async def _start_attempt(
    state: SearchState, services: SearchServices, emit: EmitSearchEvent, attempt: PlannedAttempt
) -> SearchState:
    """Record and announce the next attempt, and carry its plan and queries in the state."""
    attempt_number = state.attempt + 1
    await services.search_store.record_attempt(state.search_id, attempt_number, attempt)
    emit(
        AttemptStarted(
            attempt=attempt_number,
            query_plan=attempt.query_plan,
            queries=attempt.queries,
            used_fallback_plan=attempt.used_fallback_plan,
        )
    )
    return state.model_copy(
        update={
            "query_plans": (*state.query_plans, attempt.query_plan),
            "current_queries": attempt.queries,
            "tried_queries": (*state.tried_queries, *attempt.queries),
            "has_new_queries": True,
        }
    )


async def fetch_and_store(
    state: SearchState, services: SearchServices, emit: EmitSearchEvent
) -> SearchState:
    """Fetch the attempt's queries from every Source the Filters allow, and store the Jobs.

    Expired Jobs are deleted once, before the first attempt fetches.
    """
    now = services.clock()
    is_first_attempt = state.attempt == _FIRST_ATTEMPT
    if is_first_attempt:
        await delete_expired_jobs(services.job_store, now)
    source_adapters = _allowed_source_adapters(services.source_adapters, state.filters)
    fetch_result = await fetch_and_store_listings(
        state.current_queries, source_adapters, services.job_store, now
    )
    await services.search_store.record_failed_sources(
        state.search_id, state.attempt, fetch_result.failed_sources
    )
    _announce_source_outcomes(source_adapters, fetch_result, state.attempt, emit)
    return state


def _allowed_source_adapters(
    source_adapters: Sequence[SourceAdapter], filters: Filters
) -> list[SourceAdapter]:
    """The adapters of the Sources the Filters name, or every adapter when they name none."""
    if not filters.sources:
        return list(source_adapters)
    wanted_sources = filters.source_keys
    return [
        adapter for adapter in source_adapters if source_key(adapter.terms.source) in wanted_sources
    ]


def _announce_source_outcomes(
    source_adapters: Sequence[SourceAdapter],
    fetch_result: FetchResult,
    attempt: int,
    emit: EmitSearchEvent,
) -> None:
    """Emit, for each Source fetched, whether it failed or how many Listings it returned."""
    for adapter in source_adapters:
        source = adapter.terms.source
        if source in fetch_result.failed_sources:
            emit(SourceFailed(source=source, attempt=attempt))
            continue
        listing_count = fetch_result.listing_count_by_source.get(source, 0)
        emit(SourceFetched(source=source, attempt=attempt, listing_count=listing_count))


async def rank(state: SearchState, services: SearchServices, emit: EmitSearchEvent) -> SearchState:
    """Rank every live Job the Filters admit into the Shortlist, and show it before judging."""
    now = services.clock()
    filters = retrieval_filters(state.filters, state.profile.location_preferences, now)
    shortlist = await shortlist_jobs(
        state.profile,
        plan_terms(state.query_plans),
        filters,
        services.job_store,
        services.ranking,
        now,
    )
    shortlist_job_ids = tuple(stored.id for stored in shortlist)
    await services.search_store.record_shortlist(state.search_id, shortlist_job_ids)
    emit(JobsRanked(attempt=state.attempt, shortlist=shortlist))
    return state.model_copy(update={"shortlist_job_ids": shortlist_job_ids})


async def judge(state: SearchState, services: SearchServices, emit: EmitSearchEvent) -> SearchState:
    """Judge each Shortlisted Job in order, keeping each Match as it lands.

    A Job judged before for the same Profile and Job text answers from the LLM Cache.
    """
    shortlist = await services.job_store.find_jobs(state.shortlist_job_ids)
    judged_by_job_id = {judged.job_id: judged for judged in state.judged_jobs}
    for shortlist_rank, stored in enumerate(shortlist, start=1):
        match = await judge_job(state.profile, stored, services.ranking.judge)
        await services.search_store.save_match(state.search_id, stored.id, match, shortlist_rank)
        emit(JobJudged(job_id=stored.id, match=match))
        judged_by_job_id[stored.id] = SearchMatch(job_id=stored.id, match=match)
    return state.model_copy(update={"judged_jobs": tuple(judged_by_job_id.values())})


def strong_match_count(state: SearchState, strong_match_score: int) -> int:
    """How many judged Jobs, across every attempt so far, have a Strong Match."""
    scores = [judged.match.score for judged in state.judged_jobs if judged.match is not None]
    return sum(1 for score in scores if score >= strong_match_score)


def after_judging(
    state: SearchState, limits: SearchLimits, source_adapters: Sequence[SourceAdapter]
) -> str:
    """Broaden while it can help; finish with enough Strong Matches, or no attempts left.

    Broadening cannot help when no Source the Filters allow lists a Job the Filters admit, as
    when the Profile wants no remote work and every Source lists remote jobs only.
    """
    strong_matches = strong_match_count(state, limits.strong_match_score)
    has_enough_strong_matches = strong_matches >= limits.enough_strong_matches
    has_no_attempts_left = state.attempt >= limits.max_attempts
    broadening_cannot_find_jobs = not _sources_list_admitted_jobs(state, source_adapters)
    should_finish = has_enough_strong_matches or has_no_attempts_left or broadening_cannot_find_jobs
    if should_finish:
        return "finish"
    return "broaden"


def _sources_list_admitted_jobs(
    state: SearchState, source_adapters: Sequence[SourceAdapter]
) -> bool:
    """Whether a Source the Filters allow lists Jobs whose workplace the Filters admit."""
    workplaces = admitted_workplaces(state.filters, state.profile.location_preferences)
    allowed_adapters = _allowed_source_adapters(source_adapters, state.filters)
    return any(adapter.listed_workplaces & workplaces for adapter in allowed_adapters)


async def broaden(
    state: SearchState, services: SearchServices, emit: EmitSearchEvent
) -> SearchState:
    """Plan a wider attempt from every plan tried, keeping only the queries not yet sent.

    A plan whose queries were all sent before leaves nothing new to fetch, so the loop ends.
    """
    limits = services.limits
    strong_matches = strong_match_count(state, limits.strong_match_score)
    emit(
        Broadening(
            attempt=state.attempt,
            strong_match_count=strong_matches,
            enough_strong_matches=limits.enough_strong_matches,
        )
    )
    planning = services.query_planner.broaden(
        state.profile, state.filters, state.query_plans, strong_matches
    )
    plan, used_fallback_plan = await _planned_or_fallback(planning, state.profile)
    planned_queries = build_queries(plan, limits.max_queries_per_attempt)
    new_queries = tuple(query for query in planned_queries if query not in state.tried_queries)
    if not new_queries:
        return state.model_copy(update={"has_new_queries": False})
    attempt = PlannedAttempt(
        query_plan=plan, queries=new_queries, used_fallback_plan=used_fallback_plan
    )
    return await _start_attempt(state, services, emit, attempt)


def after_broadening(state: SearchState) -> str:
    """Fetch the new queries, or finish when Broadening found none."""
    if state.has_new_queries:
        return "fetch_and_store"
    return "finish"


async def finish(
    state: SearchState,
    services: SearchServices,
    emit: EmitSearchEvent,  # noqa: ARG001 - a node's signature
) -> SearchState:
    """Write the final ranks and complete the Search."""
    await services.search_store.rank_matches(state.search_id)
    await services.search_store.mark_completed(state.search_id, services.clock())
    return state
