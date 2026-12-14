"""A durable workflow, described without naming the library that runs it.

A workflow is a set of named steps over one Pydantic state: each step turns the state into the
next one and may emit events on the way. The runner that executes it checkpoints the state after
every step, retries the errors a step names as transient, and resumes from the last checkpoint.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel

# The next step's name that ends the workflow.
WORKFLOW_FINISHED = "finished"

type EmitEvent = Callable[[object], None]
type StepAction[S] = Callable[[S, EmitEvent], Awaitable[S]]


@dataclass(frozen=True)
class WorkflowStep[S]:
    """One step: what it does, which step comes next, and which errors are worth retrying.

    next_step is a step's name, WORKFLOW_FINISHED, or a function choosing either from the state.
    """

    name: str
    action: StepAction[S]
    next_step: str | Callable[[S], str]
    retry_on: tuple[type[Exception], ...] = ()


@dataclass(frozen=True)
class WorkflowDefinition[S: BaseModel]:
    """A workflow's state type and its steps; the first step is where it starts."""

    state_type: type[S]
    steps: tuple[WorkflowStep[S], ...]


class WorkflowRunner[S](Protocol):
    """Runs a workflow under a thread ID, checkpointing it so it can resume."""

    def run(self, thread_id: str, initial_state: S) -> AsyncIterator[object]:
        """What the steps emit, from the first step on; a step's error raises once retries end."""
        ...

    def resume(self, thread_id: str) -> AsyncIterator[object]:
        """What the steps emit, from the step after the thread's last checkpoint."""
        ...

    async def has_checkpoint(self, thread_id: str) -> bool:
        """Whether the thread has a checkpoint to resume from."""
        ...
