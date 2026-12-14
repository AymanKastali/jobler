"""The search graph's nodes and decisions, driven by a plain loop over its definition."""

from collections.abc import Sequence

from search_fakes import (
    FIRST_PLAN,
    NOW,
    PROFILE,
    PROFILE_SENTINEL,
    ConstantJudge,
    CountingSourceAdapter,
    FailingSourceAdapter,
    ScriptedQueryPlanner,
    create_running_search,
    limits,
    search_services,
    synthetic_listing,
)

from jobler.contexts.job_discovery.filters import Filters
from jobler.contexts.job_discovery.listing import Workplace
from jobler.contexts.job_discovery.search_store import SearchStatus
from jobler.contexts.job_discovery.source_adapter import SourceQuery
from jobler.infrastructure.database import STORE_UNREACHABLE_ERRORS
from jobler.infrastructure.embedder import EmbedderUnavailable
from jobler.infrastructure.structured_llm import LlmOutputInvalid, LlmUnavailable
from jobler.infrastructure.workflow_runner import WORKFLOW_FINISHED, WorkflowDefinition
from jobler.workflows.search_events import (
    AttemptStarted,
    Broadening,
    JobJudged,
    JobsRanked,
    SearchEvent,
    SourceFailed,
    SourceFetched,
)
from jobler.workflows.search_graph import SearchServices, SearchState, search_workflow
from jobler.workflows.search_results import read_search_result


async def run_definition(
    definition: WorkflowDefinition[SearchState], state: SearchState
) -> list[SearchEvent]:
    """Run each step and follow its next step until the workflow finishes; return the events."""
    steps_by_name = {step.name: step for step in definition.steps}
    events: list[SearchEvent] = []
    step = definition.steps[0]
    while True:
        state = await step.action(state, events.append)
        next_step = step.next_step if isinstance(step.next_step, str) else step.next_step(state)
        if next_step == WORKFLOW_FINISHED:
            return events
        step = steps_by_name[next_step]


NO_FILTERS = Filters()


async def run_search(services: SearchServices, filters: Filters = NO_FILTERS) -> list[SearchEvent]:
    search_id = await create_running_search(
        services.search_store, filters, remote_excluded_by_profile=False, started_at=NOW
    )
    initial_state = SearchState(search_id=search_id, profile=PROFILE, filters=filters)
    return await run_definition(search_workflow(services), initial_state)


def of_type[E](events: Sequence[SearchEvent], event_type: type[E]) -> list[E]:
    return [event for event in events if isinstance(event, event_type)]


async def test_enough_strong_matches_on_attempt_one_means_no_broadening() -> None:
    planner = ScriptedQueryPlanner()
    services = search_services(planner=planner, judge=ConstantJudge(score=70))

    events = await run_search(services)

    search = await services.search_store.get(1)
    assert of_type(events, Broadening) == []
    assert planner.plan_calls == 1
    assert planner.broaden_calls == []
    assert search is not None
    assert search.status is SearchStatus.COMPLETED
    assert search.finished_at == NOW


async def test_too_few_strong_matches_broaden_up_to_the_maximum_and_no_further() -> None:
    planner = ScriptedQueryPlanner()
    services = search_services(
        planner=planner, judge=ConstantJudge(score=30), search_limits=limits(max_attempts=3)
    )

    events = await run_search(services)

    assert len(planner.broaden_calls) == 2
    assert [event.attempt for event in of_type(events, AttemptStarted)] == [1, 2, 3]
    assert [event.attempt for event in of_type(events, Broadening)] == [1, 2]
    assert of_type(events, Broadening)[0].enough_strong_matches == 10
    tried_plans, strong_match_count = planner.broaden_calls[1]
    assert len(tried_plans) == 2
    assert strong_match_count == 0


async def test_broadening_that_yields_no_new_query_stops_the_loop() -> None:
    planner = ScriptedQueryPlanner(broadened_plans=[FIRST_PLAN])
    services = search_services(planner=planner, judge=ConstantJudge(score=30))

    events = await run_search(services)

    search = await services.search_store.get(1)
    assert len(of_type(events, Broadening)) == 1
    assert len(of_type(events, AttemptStarted)) == 1
    assert search is not None
    assert search.status is SearchStatus.COMPLETED


async def test_no_broadening_when_no_source_lists_a_job_the_filters_admit() -> None:
    planner = ScriptedQueryPlanner()
    remote_only_source = CountingSourceAdapter(workplaces=frozenset({Workplace.REMOTE}))
    services = search_services(
        source_adapters=[remote_only_source], planner=planner, judge=ConstantJudge(score=30)
    )
    on_site_in_germany = Filters(workplaces=(Workplace.ON_SITE,), countries=("DE",))

    events = await run_search(services, on_site_in_germany)

    search = await services.search_store.get(1)
    assert of_type(events, Broadening) == []
    assert planner.broaden_calls == []
    assert search is not None
    assert search.status is SearchStatus.COMPLETED


async def test_an_invalid_plan_falls_back_to_the_profile_title_and_says_so() -> None:
    planner = ScriptedQueryPlanner(plans=[LlmOutputInvalid("never fit")])
    services = search_services(planner=planner)

    events = await run_search(services)

    first_attempt = of_type(events, AttemptStarted)[0]
    search = await services.search_store.get(1)
    assert first_attempt.used_fallback_plan is True
    assert first_attempt.queries == (SourceQuery((PROFILE.title,)),)
    assert search is not None
    assert search.attempts[0].used_fallback_plan is True


async def test_an_invalid_broadened_plan_repeats_a_query_and_ends_the_loop() -> None:
    planner = ScriptedQueryPlanner(broadened_plans=[LlmOutputInvalid("never fit")])
    services = search_services(planner=planner, judge=ConstantJudge(score=30))

    events = await run_search(services)

    assert len(of_type(events, AttemptStarted)) == 1
    assert len(of_type(events, Broadening)) == 1


async def test_matches_are_unioned_across_attempts_best_first_one_per_job() -> None:
    services = search_services(judge=ConstantJudge(score=30), search_limits=limits(max_attempts=2))

    await run_search(services)

    matches = await services.search_store.matches(1)
    job_ids = [search_match.job_id for search_match in matches]
    all_live_jobs = await services.job_store.list_jobs(NOW)
    assert len(job_ids) == len(set(job_ids)) == len(all_live_jobs)


async def test_a_failing_source_is_recorded_and_the_search_continues() -> None:
    services = search_services(
        source_adapters=[CountingSourceAdapter(), FailingSourceAdapter("broken")]
    )

    events = await run_search(services)

    search = await services.search_store.get(1)
    assert SourceFailed(source="broken", attempt=1) in events
    assert search is not None
    assert search.attempts[0].failed_sources == ("broken",)
    assert search.status is SearchStatus.COMPLETED


async def test_the_source_filter_skips_other_sources() -> None:
    wanted, other = CountingSourceAdapter("wanted"), CountingSourceAdapter("other")
    services = search_services(source_adapters=[wanted, other])

    events = await run_search(services, Filters(sources=("wanted",)))

    assert other.fetch_counts.total() == 0
    assert {event.source for event in of_type(events, SourceFetched)} == {"wanted"}


async def test_expired_job_cleanup_runs_on_the_first_attempt_only() -> None:
    services = search_services(judge=ConstantJudge(score=30), search_limits=limits(max_attempts=2))
    expired = synthetic_listing("himalayas", "expired", "Expired")
    await services.job_store.save_listings([expired], NOW)
    deleted_counts: list[int] = []
    delete_expired = services.job_store.delete_expired

    async def counting_delete_expired(*arguments: object) -> int:
        deleted = await delete_expired(*arguments)  # type: ignore[arg-type]
        deleted_counts.append(deleted)
        return deleted

    services.job_store.delete_expired = counting_delete_expired  # type: ignore[method-assign]

    await run_search(services)

    assert len(deleted_counts) == 1


async def test_rank_emits_the_shortlist_before_any_job_is_judged() -> None:
    services = search_services()

    events = await run_search(services)

    first_types = [type(event) for event in events[:4]]
    ranked = of_type(events, JobsRanked)[0]
    judged = of_type(events, JobJudged)
    assert first_types == [AttemptStarted, SourceFetched, JobsRanked, JobJudged]
    assert [event.job_id for event in judged] == [stored.id for stored in ranked.shortlist]


async def test_no_event_carries_profile_text() -> None:
    services = search_services(judge=ConstantJudge(score=30))

    events = await run_search(services)
    result = await read_search_result(1, services.search_store, services.job_store)

    assert all(PROFILE_SENTINEL not in repr(event) for event in events)
    assert PROFILE_SENTINEL not in repr(result)


def test_retry_on_names_the_model_and_store_errors_for_every_step_that_calls_them() -> None:
    definition = search_workflow(search_services())
    transient_errors = {LlmUnavailable, EmbedderUnavailable, *STORE_UNREACHABLE_ERRORS}

    for step in definition.steps:
        assert set(step.retry_on) == transient_errors, step.name


def test_the_workflow_starts_by_planning_and_ends_by_finishing() -> None:
    definition = search_workflow(search_services())

    assert definition.state_type is SearchState
    assert definition.steps[0].name == "plan_queries"
    finish = next(step for step in definition.steps if step.name == "finish")
    assert finish.next_step == WORKFLOW_FINISHED
