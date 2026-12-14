"""The LangGraph runner: steps in order, events streamed, transient errors retried, resumes."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import pytest
from pydantic import BaseModel

from jobler.infrastructure.langgraph_runner import (
    TRANSIENT_FAILURE_ATTEMPTS,
    in_memory_workflow_runner,
    postgres_workflow_runner,
)
from jobler.infrastructure.workflow_runner import (
    WORKFLOW_FINISHED,
    EmitEvent,
    WorkflowDefinition,
    WorkflowStep,
)

THREAD_ID = "thread-1"


class CounterState(BaseModel):
    count: int = 0


class StepBFailure(Exception):
    """An error step b raises on purpose."""


@dataclass
class CounterWorkflow:
    """a adds 1, b adds 10, then b loops back to a until the count reaches loop_until."""

    loop_until: int = 11
    b_failures: list[Exception] = field(default_factory=list)
    retry_on: tuple[type[Exception], ...] = ()
    a_runs: int = 0
    b_runs: int = 0

    async def step_a(self, state: CounterState, emit: EmitEvent) -> CounterState:
        self.a_runs += 1
        emit(f"a:{state.count}")
        return CounterState(count=state.count + 1)

    async def step_b(self, state: CounterState, emit: EmitEvent) -> CounterState:
        self.b_runs += 1
        if self.b_failures:
            raise self.b_failures.pop(0)
        emit(f"b:{state.count}")
        return CounterState(count=state.count + 10)

    def after_b(self, state: CounterState) -> str:
        if state.count >= self.loop_until:
            return WORKFLOW_FINISHED
        return "a"

    def definition(self) -> WorkflowDefinition[CounterState]:
        return WorkflowDefinition(
            state_type=CounterState,
            steps=(
                WorkflowStep(name="a", action=self.step_a, next_step="b"),
                WorkflowStep(
                    name="b", action=self.step_b, next_step=self.after_b, retry_on=self.retry_on
                ),
            ),
        )


async def collect(events: AsyncIterator[object]) -> list[object]:
    return [event async for event in events]


async def test_steps_run_in_order_and_their_events_stream_out() -> None:
    runner = in_memory_workflow_runner(CounterWorkflow().definition())

    events = await collect(runner.run(THREAD_ID, CounterState()))

    assert events == ["a:0", "b:1"]


async def test_a_chooser_loops_and_then_finishes() -> None:
    runner = in_memory_workflow_runner(CounterWorkflow(loop_until=22).definition())

    events = await collect(runner.run(THREAD_ID, CounterState()))

    assert events == ["a:0", "b:1", "a:11", "b:12"]


async def test_a_retryable_error_is_retried_and_then_succeeds() -> None:
    workflow = CounterWorkflow(
        b_failures=[TimeoutError(), TimeoutError()], retry_on=(TimeoutError,)
    )
    runner = in_memory_workflow_runner(workflow.definition(), retry_initial_interval_seconds=0)

    events = await collect(runner.run(THREAD_ID, CounterState()))

    assert events == ["a:0", "b:1"]
    assert workflow.b_runs == 3


async def test_a_retryable_error_that_persists_raises_after_three_attempts() -> None:
    workflow = CounterWorkflow(
        b_failures=[TimeoutError() for _ in range(5)], retry_on=(TimeoutError,)
    )
    runner = in_memory_workflow_runner(workflow.definition(), retry_initial_interval_seconds=0)

    with pytest.raises(TimeoutError):
        await collect(runner.run(THREAD_ID, CounterState()))

    assert workflow.b_runs == TRANSIENT_FAILURE_ATTEMPTS


async def test_an_unlisted_error_is_not_retried() -> None:
    workflow = CounterWorkflow(b_failures=[StepBFailure()], retry_on=(TimeoutError,))
    runner = in_memory_workflow_runner(workflow.definition(), retry_initial_interval_seconds=0)

    with pytest.raises(StepBFailure):
        await collect(runner.run(THREAD_ID, CounterState()))

    assert workflow.b_runs == 1


async def test_resume_continues_from_the_last_checkpoint_without_rerunning_finished_steps() -> None:
    workflow = CounterWorkflow(b_failures=[StepBFailure()])
    runner = in_memory_workflow_runner(workflow.definition())
    with pytest.raises(StepBFailure):
        await collect(runner.run(THREAD_ID, CounterState()))

    events = await collect(runner.resume(THREAD_ID))

    assert events == ["b:1"]
    assert workflow.a_runs == 1


async def test_a_thread_has_a_checkpoint_once_it_has_run() -> None:
    runner = in_memory_workflow_runner(CounterWorkflow().definition())

    has_checkpoint_before = await runner.has_checkpoint(THREAD_ID)
    await collect(runner.run(THREAD_ID, CounterState()))

    assert has_checkpoint_before is False
    assert await runner.has_checkpoint(THREAD_ID) is True


@pytest.mark.postgres
async def test_the_postgres_checkpointer_resumes_across_runner_instances(
    test_database_url: str,
) -> None:
    workflow = CounterWorkflow(b_failures=[StepBFailure()])
    thread_id = f"resume-across-runners-{id(workflow)}"
    async with postgres_workflow_runner(workflow.definition(), test_database_url) as runner:
        with pytest.raises(StepBFailure):
            await collect(runner.run(thread_id, CounterState()))

    async with postgres_workflow_runner(workflow.definition(), test_database_url) as runner:
        events = await collect(runner.resume(thread_id))

    assert events == ["b:1"]
    assert workflow.a_runs == 1
