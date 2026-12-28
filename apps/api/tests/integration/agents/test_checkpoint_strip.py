"""The nightly strip of superseded checkpoint state, against real Postgres and the real agent graph.

Each tool call is dispatched as a Send carrying the whole state, so every tool step leaves
a __pregel_tasks write and blob as large as the thread. Only the head checkpoint (and its
parent) are ever loaded whole; older ones are read only for the messages delta replay.
"""

from typing import Any, cast
from uuid import uuid4

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.base.id import uuid6
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command, interrupt
from psycopg import AsyncConnection
from psycopg.rows import TupleRow
from psycopg_pool import AsyncConnectionPool
import pytest

from app.constants.general import CHECKPOINT_ACTIVE_WINDOW_DAYS, CHECKPOINT_MESSAGES_CHANNEL
from app.override.langgraph_bigtool.agent_config import AgentConfig, ToolRetrievalConfig
from app.override.langgraph_bigtool.create_agent import create_agent
from app.workers.tasks.checkpoint_retention_tasks import (
    prune_thread_versions,
    strip_superseded_state,
)
from tests.helpers import BindableToolsFakeModel, uuid6_aged

pytestmark = pytest.mark.integration

_SUPERSEDED_WRITES = """
SELECT count(*) FROM checkpoint_writes w
WHERE w.thread_id = %(thread)s AND w.channel <> %(delta)s
  AND w.checkpoint_id NOT IN (
      SELECT c.checkpoint_id FROM checkpoints c WHERE c.thread_id = %(thread)s
      ORDER BY c.checkpoint_id DESC LIMIT 2
  )"""

_UNREFERENCED_BLOBS = """
SELECT count(*) FROM checkpoint_blobs b
WHERE b.thread_id = %(thread)s AND b.channel <> %(delta)s
  AND NOT EXISTS (
      SELECT 1 FROM (
          SELECT checkpoint FROM checkpoints WHERE thread_id = %(thread)s
          ORDER BY checkpoint_id DESC LIMIT 2
      ) c WHERE c.checkpoint->'channel_versions'->>b.channel = b.version
  )"""


_ADDITIONS: list[tuple[int, int]] = []


@tool
def add_numbers(a: int, b: int) -> str:
    """Add two numbers."""
    _ADDITIONS.append((a, b))
    return str(a + b)


@tool
def confirm(question: str) -> str:
    """Ask the user to confirm before going on."""
    return str(interrupt(question))


def _call(name: str, args: dict[str, Any], *more: tuple[str, dict[str, Any]]) -> AIMessage:
    calls = [(name, args), *more]
    return AIMessage(
        content="",
        tool_calls=[{"name": n, "args": a, "id": uuid4().hex} for n, a in calls],
    )


def _graph(checkpointer: AsyncPostgresSaver, replies: list[BaseMessage]) -> CompiledStateGraph:
    registry = {"add_numbers": add_numbers, "confirm": confirm}
    builder = create_agent(
        llm=BindableToolsFakeModel(responses=replies),
        tool_registry=registry,
        tools_config=ToolRetrievalConfig(
            disable_retrieve_tools=True, initial_tool_ids=list(registry)
        ),
        agent_config=AgentConfig(agent_name="checkpoint_strip_test_agent"),
    )
    return builder.compile(checkpointer=checkpointer, store=InMemoryStore())


def _tuple_pool(checkpointer: AsyncPostgresSaver) -> AsyncConnectionPool[AsyncConnection[TupleRow]]:
    """Type the fixture pool as CheckpointerManager does: tuple rows, the saver picks dict rows."""
    return cast(AsyncConnectionPool[AsyncConnection[TupleRow]], checkpointer.conn)


def _config() -> RunnableConfig:
    return {"configurable": {"thread_id": str(uuid4()), "user_id": str(uuid4())}}


def _transcript(messages: list[BaseMessage]) -> list[tuple[str, str | None, Any]]:
    return [(m.type, m.id, m.content) for m in messages]


async def _count(
    pool: AsyncConnectionPool[AsyncConnection[TupleRow]], sql: str, thread: str
) -> int:
    async with pool.connection() as conn, conn.cursor() as cur:
        await cur.execute(sql.encode(), {"thread": thread, "delta": CHECKPOINT_MESSAGES_CHANNEL})
        row = await cur.fetchone()
    assert row is not None
    return int(row[0])


async def test_strip_drops_superseded_state_and_the_thread_reads_and_continues_unchanged(
    pg_checkpointer: AsyncPostgresSaver,
) -> None:
    pool = _tuple_pool(pg_checkpointer)
    replies: list[BaseMessage] = []
    for turn in range(3):
        replies += [_call("add_numbers", {"a": turn, "b": 1}), AIMessage(content=f"done {turn}")]
    replies.append(AIMessage(content="fourth turn"))
    graph = _graph(pg_checkpointer, replies)
    config = _config()
    thread = config["configurable"]["thread_id"]
    for turn in range(3):
        await graph.ainvoke({"messages": [HumanMessage(content=f"turn {turn}")]}, config)
    before = await graph.aget_state(config)
    assert await _count(pool, _SUPERSEDED_WRITES, thread) > 0
    assert await _count(pool, _UNREFERENCED_BLOBS, thread) > 0

    stripped = await strip_superseded_state(pool)

    assert stripped["stripped_writes"] > 0
    assert stripped["stripped_bytes"] > 0
    assert await _count(pool, _SUPERSEDED_WRITES, thread) == 0
    assert await _count(pool, _UNREFERENCED_BLOBS, thread) == 0
    after = await graph.aget_state(config)
    assert _transcript(after.values["messages"]) == _transcript(before.values["messages"])
    assert after.values == before.values
    result = await graph.ainvoke({"messages": [HumanMessage(content="turn 3")]}, config)
    assert _transcript(result["messages"])[: len(before.values["messages"])] == _transcript(
        before.values["messages"]
    )
    assert result["messages"][-1].content == "fourth turn"


async def test_a_paused_thread_resumes_after_the_strip_without_rerunning_finished_calls(
    pg_checkpointer: AsyncPostgresSaver,
) -> None:
    pool = _tuple_pool(pg_checkpointer)
    graph = _graph(
        pg_checkpointer,
        [
            _call("add_numbers", {"a": 1, "b": 2}),
            AIMessage(content="three"),
            _call("add_numbers", {"a": 40, "b": 2}, ("confirm", {"question": "send it?"})),
            AIMessage(content="sent"),
        ],
    )
    config = _config()
    _ADDITIONS.clear()
    await graph.ainvoke({"messages": [HumanMessage(content="add")]}, config)
    paused = await graph.ainvoke({"messages": [HumanMessage(content="send")]}, config)
    assert paused["__interrupt__"]
    head = await pg_checkpointer.aget_tuple(config)

    await strip_superseded_state(pool)

    assert await pg_checkpointer.aget_tuple(config) == head
    resumed = await graph.ainvoke(Command[str](resume="yes"), config)
    tool_results = [m.content for m in resumed["messages"] if isinstance(m, ToolMessage)]
    assert sorted(tool_results) == sorted(["3", "42", "yes"])
    assert _ADDITIONS == [(1, 2), (40, 2)]
    assert resumed["messages"][-1].content == "sent"


_STATE = "state"


async def _put(
    saver: AsyncPostgresSaver,
    thread: str,
    ns: str,
    parent: str | None,
    version: str,
    *,
    days_ago: float = 0,
) -> str:
    """Store a checkpoint holding a blob of _STATE at version, plus one _STATE write on it."""
    checkpoint = empty_checkpoint()
    checkpoint["id"] = uuid6_aged(days_ago) if days_ago else str(uuid6())
    checkpoint["channel_values"] = {_STATE: [version]}
    checkpoint["channel_versions"] = {_STATE: version}
    target: dict[str, str] = {"thread_id": thread, "checkpoint_ns": ns}
    if parent is not None:
        target["checkpoint_id"] = parent
    stored = await saver.aput({"configurable": target}, checkpoint, {}, {_STATE: version})
    await saver.aput_writes(stored, [(_STATE, [version])], task_id=str(uuid4()))
    return checkpoint["id"]


async def _surviving(
    pool: AsyncConnectionPool[AsyncConnection[TupleRow]], thread: str, ns: str
) -> tuple[set[str], set[str]]:
    """Return the checkpoint ids still holding _STATE writes, and the _STATE blob versions left."""
    async with pool.connection() as conn, conn.cursor() as cur:
        await cur.execute(
            "SELECT checkpoint_id FROM checkpoint_writes"
            " WHERE thread_id = %s AND checkpoint_ns = %s AND channel = %s",
            (thread, ns, _STATE),
        )
        writes = {row[0] for row in await cur.fetchall()}
        await cur.execute(
            "SELECT version FROM checkpoint_blobs"
            " WHERE thread_id = %s AND checkpoint_ns = %s AND channel = %s",
            (thread, ns, _STATE),
        )
        blobs = {row[0] for row in await cur.fetchall()}
    return writes, blobs


async def test_each_namespace_keeps_its_own_head_and_parent(
    pg_checkpointer: AsyncPostgresSaver,
) -> None:
    pool = _tuple_pool(pg_checkpointer)
    thread = str(uuid4())
    a1 = await _put(pg_checkpointer, thread, "", None, "a1")
    a2 = await _put(pg_checkpointer, thread, "", a1, "a2")
    a3 = await _put(pg_checkpointer, thread, "", a2, "a3")
    b1 = await _put(pg_checkpointer, thread, "sub", None, "b1")
    b2 = await _put(pg_checkpointer, thread, "sub", b1, "b2")

    await strip_superseded_state(pool)

    assert await _surviving(pool, thread, "") == ({a2, a3}, {"a2", "a3"})
    assert await _surviving(pool, thread, "sub") == ({b1, b2}, {"b1", "b2"})


async def test_a_forked_head_keeps_its_real_parent_not_the_second_newest(
    pg_checkpointer: AsyncPostgresSaver,
) -> None:
    pool = _tuple_pool(pg_checkpointer)
    thread = str(uuid4())
    c1 = await _put(pg_checkpointer, thread, "", None, "c1")
    c2 = await _put(pg_checkpointer, thread, "", c1, "c2")
    await _put(pg_checkpointer, thread, "", c2, "c3")
    fork = await _put(pg_checkpointer, thread, "", c1, "c4")

    await strip_superseded_state(pool)

    assert await _surviving(pool, thread, "") == ({c1, fork}, {"c1", "c4"})


async def test_only_threads_written_in_the_active_window_are_visited(
    pg_checkpointer: AsyncPostgresSaver,
) -> None:
    """Re-reading every idle thread each night held the disk for minutes; one was cut while active."""
    pool = _tuple_pool(pg_checkpointer)
    idle, active = str(uuid4()), str(uuid4())
    kept: dict[str, list[str]] = {}
    for thread, newest in ((idle, CHECKPOINT_ACTIVE_WINDOW_DAYS + 1), (active, 1)):
        parent = None
        kept[thread] = []
        for step, age in enumerate((newest + 20, newest + 10, newest)):
            parent = await _put(pg_checkpointer, thread, "", parent, f"v{step}", days_ago=age)
            kept[thread].append(parent)

    await strip_superseded_state(pool)

    assert await _surviving(pool, idle, "") == (set(kept[idle]), {"v0", "v1", "v2"})
    assert await _surviving(pool, active, "") == (set(kept[active][1:]), {"v1", "v2"})


async def test_the_version_prune_scans_only_threads_written_in_the_active_window(
    pg_checkpointer: AsyncPostgresSaver,
) -> None:
    pool = _tuple_pool(pg_checkpointer)
    scanned_before = (await prune_thread_versions(pool))["threads_scanned"]
    for newest in (CHECKPOINT_ACTIVE_WINDOW_DAYS + 1, 1):
        thread = str(uuid4())
        first = await _put(pg_checkpointer, thread, "", None, "v0", days_ago=newest + 1)
        await _put(pg_checkpointer, thread, "", first, "v1", days_ago=newest)

    assert (await prune_thread_versions(pool))["threads_scanned"] == scanned_before + 1
