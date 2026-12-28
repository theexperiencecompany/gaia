"""Every graph tool call acts at most once, however often its step is run again."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import patch

import fakeredis
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.errors import GraphInterrupt
from langgraph.runtime import Runtime
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command
import pytest

from app.agents.tools.core.registry import Tool
from app.constants.comms import TURN_ENDING_TOOL_NAMES
from app.constants.hil import MCP_READ_ONLY_HINT
from app.db.redis import redis_cache
from app.models.execute_models import ToolEffect
from app.models.stream_events import ToolRunOutcome
from app.override.langgraph_bigtool import dynamic_tool_node
from app.override.langgraph_bigtool.dynamic_tool_node import DynamicToolNode
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from tests._harness.loop_clock import LoopClock
from tests._harness.waits import never, quiet

pytestmark = pytest.mark.unit


class _World:
    """What the tools did, and how the next call of the sending tool ends."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.ends: Any = None

    def tools(self) -> list[Any]:
        async def act(to: str) -> str:
            self.sent.append(to)
            if self.ends is not None:
                return await self.ends()
            return f"sent to {to}"

        @tool
        async def send_note(to: str) -> str:
            """Send a note."""
            return await act(to)

        @tool
        async def read_notes(to: str) -> str:
            """Read the notes."""
            self.sent.append(f"read {to}")
            return "none"

        @tool
        async def spawn_subagent(to: str) -> str:
            """Run a subagent."""
            return await act(to)

        read_notes.metadata = {MCP_ANNOTATIONS_METADATA_KEY: {MCP_READ_ONLY_HINT: True}}
        return [send_note, read_notes, spawn_subagent]


@pytest.fixture
def world() -> _World:
    return _World()


@pytest.fixture(autouse=True)
async def redis() -> AsyncIterator[Any]:
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    with patch.object(redis_cache, "redis", client):
        yield client
    await client.aclose()


async def _step(
    world: _World,
    name: str = "send_note",
    *,
    call_id: str = "call_1",
    thread: str = "t1",
    asked_in: str = "m1",
    to: str = "ann",
) -> Any:
    """Run one step holding the call, on a node of its own, as a new process would."""
    node = DynamicToolNode({t.name: t for t in world.tools()})
    call = {"name": name, "args": {"to": to}, "id": call_id, "type": "tool_call"}
    config: Any = {"configurable": {"thread_id": thread}}
    return await node._afunc(
        {"messages": [AIMessage(content="", id=asked_in, tool_calls=[call])]},
        config,
        Runtime(store=InMemoryStore()),
    )


async def _call(world: _World, name: str = "send_note", **step: str) -> ToolMessage:
    """Return the step's one tool message."""
    (message,) = (await _step(world, name, **step))["messages"]
    return message


async def _cut_off(world: _World, name: str = "send_note") -> None:
    """Start the call and end its process once the tool has acted."""
    world.ends = never
    step = asyncio.create_task(_call(world, name))
    await quiet()
    step.cancel()
    await asyncio.wait({step})
    world.ends = None


@pytest.mark.regression
async def test_a_step_run_again_answers_a_finished_call_without_acting_twice(world: _World) -> None:
    """Only calls sent through execute were kept: a tool the run held itself acted again."""
    first = await _call(world)
    again = await _call(world)

    assert world.sent == ["ann"]
    assert again == first


@pytest.mark.parametrize("artifact", [ToolRunOutcome(exit_code=3, failed=True), {"kept": ["a"]}])
async def test_an_answer_from_the_earlier_run_keeps_what_came_beside_its_text(
    world: _World, artifact: object
) -> None:
    """A command that failed read as one that ran fine once its step was run again."""

    @tool(response_format="content_and_artifact")
    async def run_command(to: str) -> tuple[str, object]:
        """Run a command."""
        world.sent.append(to)
        return "no such file", artifact

    with patch.object(world, "tools", return_value=[run_command]):
        first = await _call(world, "run_command")
        again = await _call(world, "run_command")

    assert world.sent == ["ann"]
    assert again == first
    assert again.artifact == artifact


async def test_a_call_nothing_could_name_again_just_runs(world: _World, redis: Any) -> None:
    await _call(world, thread="")
    await _call(world, call_id="")
    unknown = await _call(world, "no_such_tool")

    assert world.sent == ["ann", "ann"]
    assert "no_such_tool is not a valid tool" in str(unknown.content)
    assert await redis.keys("*") == []


async def test_two_calls_of_one_message_under_one_id_both_run(world: _World) -> None:
    await _call(world, to="ann")
    await _call(world, to="bob")
    await _call(world, "spawn_subagent", to="ann")

    assert world.sent == ["ann", "bob", "ann"]


@pytest.mark.regression
async def test_a_call_cut_off_midway_is_not_repeated_but_checked(world: _World) -> None:
    await _cut_off(world)
    again = await _call(world)

    assert world.sent == ["ann"]
    assert (again.status, again.name, again.artifact) == ("error", "send_note", None)
    assert "'send_note' was sent before this run restarted" in str(again.content)
    assert "Check its effect" in str(again.content)


async def test_a_call_past_the_nodes_time_limit_keeps_its_claim(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = LoopClock(monkeypatch)
    world.ends = never
    late = asyncio.create_task(_call(world))
    await quiet()
    clock.move(dynamic_tool_node.TOOL_EXECUTION_TIMEOUT_SECONDS + 1)
    assert "timed out" in str((await late).content)
    world.ends = None

    assert "Check its effect" in str((await _call(world)).content)
    assert world.sent == ["ann"]


async def test_a_call_that_failed_may_be_run_again(world: _World) -> None:
    async def fails() -> str:
        raise ValueError("no such person")

    world.ends = fails
    assert (await _call(world)).status == "error"
    world.ends = None

    assert (await _call(world)).content == "sent to ann"
    assert world.sent == ["ann", "ann"]


async def test_a_call_paused_for_the_user_runs_when_it_resumes(world: _World) -> None:
    async def pauses() -> str:
        raise GraphInterrupt

    world.ends = pauses
    with pytest.raises(GraphInterrupt):
        await _call(world)
    world.ends = None

    assert (await _call(world)).content == "sent to ann"


async def test_a_call_that_changes_graph_state_makes_the_change_again(world: _World) -> None:
    async def updates() -> Any:
        return Command(update={"messages": [ToolMessage("planned", tool_call_id="call_1")]})

    world.ends = updates
    first, again = await _step(world), await _step(world)

    assert isinstance(first[0], Command)
    assert again == first
    assert world.sent == ["ann", "ann"]


async def test_a_call_id_used_again_names_another_call(world: _World) -> None:
    """Some models number their calls anew in every message: the second was answered by the first."""
    await _call(world, thread="t1")
    await _call(world, thread="t2")
    await _call(world, call_id="call_2")
    await _call(world, asked_in="m2")

    assert world.sent == ["ann"] * 4


async def test_a_cut_off_subagent_is_entered_again_to_go_on(world: _World) -> None:
    await _cut_off(world, "spawn_subagent")

    assert (await _call(world, "spawn_subagent")).content == "sent to ann"
    assert (await _call(world, "spawn_subagent")).content == "sent to ann"
    assert world.sent == ["ann", "ann"]


@pytest.mark.parametrize("name", sorted(TURN_ENDING_TOOL_NAMES))
async def test_a_reply_run_again_says_again_what_it_answers(
    world: _World, redis: Any, name: str
) -> None:
    """The run keeps it in memory: answered from before, the rerun reply lost its files."""

    @tool(name)
    async def ending(to: str) -> str:
        """End the turn."""
        world.sent.append(to)
        return "Noted."

    with patch.object(world, "tools", return_value=[ending]):
        await _call(world, name)
        await _call(world, name)

    assert world.sent == ["ann", "ann"]
    assert await redis.keys("*") == []


async def test_a_call_that_only_reads_runs_again(world: _World, redis: Any) -> None:
    await _call(world, "read_notes")
    await _call(world, "read_notes")

    assert world.sent == ["read ann", "read ann"]
    assert await redis.keys("*") == []


@pytest.mark.parametrize(("effect", "times"), [(ToolEffect.READ, 2), (ToolEffect.WRITE, 1)])
async def test_the_registrys_word_stands_over_the_tools_own(
    world: _World, effect: ToolEffect, times: int
) -> None:
    tools = world.tools()
    for each in tools:
        Tool(tool=each, name=each.name, effect=effect)
    with patch.object(world, "tools", return_value=tools):
        await _call(world, "read_notes")
        await _call(world, "read_notes")

    assert world.sent == ["read ann"] * times
