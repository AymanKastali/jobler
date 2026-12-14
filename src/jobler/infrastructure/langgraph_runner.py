"""The LangGraph runner: runs a WorkflowDefinition as a LangGraph StateGraph with a checkpointer.

The only module that imports LangGraph. Each step becomes a node with a retry policy for the errors
it names; the checkpointer saves the state after every node, under the thread ID, so a failed or
interrupted run resumes after its last finished node.

The checkpointed state is the step state as JSON, validated back before each step, so the
checkpointer never pickles a domain type.
"""

from collections.abc import AsyncGenerator, AsyncIterator, Awaitable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any, Protocol

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel

from jobler.infrastructure.workflow_runner import (
    WORKFLOW_FINISHED,
    WorkflowDefinition,
    WorkflowStep,
)

# A step failing with an error it names as transient runs this many times in all, with
# exponential backoff between the runs.
TRANSIENT_FAILURE_ATTEMPTS = 3
DEFAULT_RETRY_INITIAL_INTERVAL_SECONDS = 0.5

# The tables AsyncPostgresSaver.setup() creates; they are the library's, not Alembic's.
CHECKPOINT_TABLES = frozenset(
    {"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"}
)

# SQLAlchemy names its driver in the URL scheme; psycopg's connection string does not.
_SQLALCHEMY_PSYCOPG_SCHEME = "postgresql+psycopg://"
_PSYCOPG_SCHEME = "postgresql://"
_STREAM_MODE = "custom"
# Each step's checkpoint is written before the next step starts, so a killed process loses at most
# the step it was running.
_DURABILITY = "sync"

# One Search runs at a time, so two connections suffice. The pool checks a connection before
# lending it, so one the database dropped is replaced instead of failing every later Search.
_CHECKPOINT_POOL_MIN_SIZE = 1
_CHECKPOINT_POOL_MAX_SIZE = 2
# The connection settings AsyncPostgresSaver requires: its own commits, no server-side prepared
# statements, and rows as dicts.
_CHECKPOINT_CONNECTION_SETTINGS = {
    "autocommit": True,
    "prepare_threshold": 0,
    "row_factory": dict_row,
}


class _GraphState(BaseModel):
    """LangGraph's state: the step state as JSON, so no checkpoint pickles a domain type."""

    state: dict[str, Any]


class _StepNode(Protocol):
    """A LangGraph node: LangGraph passes the state by the parameter name state."""

    def __call__(self, state: _GraphState) -> Awaitable[_GraphState]: ...


class LangGraphWorkflowRunner[S: BaseModel]:
    """Runs one workflow definition, checkpointing every step with the given checkpointer."""

    def __init__(
        self,
        definition: WorkflowDefinition[S],
        checkpointer: BaseCheckpointSaver,
        retry_initial_interval_seconds: float = DEFAULT_RETRY_INITIAL_INTERVAL_SECONDS,
    ) -> None:
        self._graph = _compiled_graph(definition, checkpointer, retry_initial_interval_seconds)

    def run(self, thread_id: str, initial_state: S) -> AsyncIterator[object]:
        graph_input = _GraphState(state=initial_state.model_dump(mode="json"))
        return self._stream(graph_input, thread_id)

    def resume(self, thread_id: str) -> AsyncIterator[object]:
        # No input: LangGraph continues the thread from its last checkpoint.
        return self._stream(None, thread_id)

    async def has_checkpoint(self, thread_id: str) -> bool:
        latest_checkpoint = await self._graph.aget_state(_thread_config(thread_id))
        # A thread with no checkpoint reads as an empty snapshot that was never created.
        return latest_checkpoint.created_at is not None

    def _stream(self, graph_input: _GraphState | None, thread_id: str) -> AsyncIterator[object]:
        return self._graph.astream(
            graph_input,
            _thread_config(thread_id),
            stream_mode=_STREAM_MODE,
            durability=_DURABILITY,
        )


def in_memory_workflow_runner[S: BaseModel](
    definition: WorkflowDefinition[S],
    retry_initial_interval_seconds: float = DEFAULT_RETRY_INITIAL_INTERVAL_SECONDS,
) -> LangGraphWorkflowRunner[S]:
    """A runner whose checkpoints live in memory, for tests: gone when the process ends."""
    return LangGraphWorkflowRunner(definition, InMemorySaver(), retry_initial_interval_seconds)


def postgres_workflow_runner[S: BaseModel](
    definition: WorkflowDefinition[S], database_url: str
) -> AbstractAsyncContextManager[LangGraphWorkflowRunner[S]]:
    """A runner whose checkpoints live in Postgres, with the checkpoint tables set up first."""
    return _postgres_workflow_runner(definition, database_url)


@asynccontextmanager
async def _postgres_workflow_runner[S: BaseModel](
    definition: WorkflowDefinition[S], database_url: str
) -> AsyncGenerator[LangGraphWorkflowRunner[S]]:
    connection_string = database_url.replace(_SQLALCHEMY_PSYCOPG_SCHEME, _PSYCOPG_SCHEME, 1)
    checkpoint_pool: AsyncConnectionPool[AsyncConnection[DictRow]] = AsyncConnectionPool(
        connection_string,
        connection_class=AsyncConnection[DictRow],
        min_size=_CHECKPOINT_POOL_MIN_SIZE,
        max_size=_CHECKPOINT_POOL_MAX_SIZE,
        kwargs=_CHECKPOINT_CONNECTION_SETTINGS,
        check=AsyncConnectionPool[AsyncConnection[DictRow]].check_connection,
        open=False,
    )
    async with checkpoint_pool:
        checkpointer = AsyncPostgresSaver(conn=checkpoint_pool)
        await checkpointer.setup()
        yield LangGraphWorkflowRunner(definition, checkpointer)


def _compiled_graph[S: BaseModel](
    definition: WorkflowDefinition[S],
    checkpointer: BaseCheckpointSaver,
    retry_initial_interval_seconds: float,
) -> Any:  # noqa: ANN401 - LangGraph's compiled graph type stays inside this module
    graph = StateGraph(_GraphState)
    for step in definition.steps:
        retry_policy = _retry_policy(step, retry_initial_interval_seconds)
        graph.add_node(step.name, _node(definition.state_type, step), retry_policy=retry_policy)
    for step in definition.steps:
        _add_next_step(graph, definition.state_type, step)
    first_step = definition.steps[0]
    graph.add_edge(START, first_step.name)
    return graph.compile(checkpointer=checkpointer)


def _node[S: BaseModel](state_type: type[S], step: WorkflowStep[S]) -> _StepNode:
    async def run_step(state: _GraphState) -> _GraphState:
        step_state = state_type.model_validate(state.state)
        next_state = await step.action(step_state, get_stream_writer())
        return _GraphState(state=next_state.model_dump(mode="json"))

    return run_step


def _retry_policy[S: BaseModel](
    step: WorkflowStep[S], retry_initial_interval_seconds: float
) -> RetryPolicy | None:
    if not step.retry_on:
        return None
    return RetryPolicy(
        max_attempts=TRANSIENT_FAILURE_ATTEMPTS,
        initial_interval=retry_initial_interval_seconds,
        retry_on=step.retry_on,
    )


def _add_next_step[S: BaseModel](
    graph: StateGraph, state_type: type[S], step: WorkflowStep[S]
) -> None:
    next_step = step.next_step
    if isinstance(next_step, str):
        graph.add_edge(step.name, _graph_node_name(next_step))
        return
    choose_next_step = next_step

    def choose(graph_state: _GraphState) -> str:
        state = state_type.model_validate(graph_state.state)
        return _graph_node_name(choose_next_step(state))

    graph.add_conditional_edges(step.name, choose)


def _graph_node_name(step_name: str) -> str:
    if step_name == WORKFLOW_FINISHED:
        return END
    return step_name


def _thread_config(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id}}
