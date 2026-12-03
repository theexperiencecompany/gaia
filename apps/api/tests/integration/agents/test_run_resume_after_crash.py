"""A run killed mid-call resumes on its own thread without acting twice (T4a).

Real: the executor's spawner and the spawn graph with its middleware, the execute proxy and
its per-call effect claims, the subagent runner, the resume path, and the checkpointer
(Postgres under USE_REAL_SERVICES=1, in-memory otherwise). Replaced: the model, the effect
tool behind the proxy, and the context and store seams. Not exercised: a real process death
(the run's task is cancelled mid-call) and the sweep that will find the dead run (phase 3):
the test records the run as unfinished the way that sweep will.
"""

import asyncio
from unittest.mock import AsyncMock, patch

from langchain_core.tools import BaseTool, tool
from langgraph.checkpoint.base import BaseCheckpointSaver
import pytest

from app.agents.core.background.running_registry import UnfinishedSubagents
from app.agents.core.subagents import spawn_agent
from app.agents.core.subagents.subagent_runner import subagent_row_id
from app.agents.tools.execute.execute_tool import execute
from app.agents.tools.execute.resolver import ResolvedTool
from app.models.agent_models import UnfinishedSubagent
from tests.integration.agents.spawn_run import (
    SPAWN_CALL_ID,
    ScriptedWorker,
    Turn,
    finish,
    spawn_harness,
)

pytestmark = pytest.mark.integration

EFFECTS = 40
#: The effect in flight when the run is killed: its side effect has happened, its result never came back.
KILLED_AT = 20
TASK = "Record effects 0 to 39, one per call."
_DISPATCH = "app.agents.tools.execute.dispatch"


class _EffectWorker(ScriptedWorker):
    """Records one effect per turn through the execute proxy, then finishes."""

    def next_turn(self) -> Turn:
        index = self.log.turns
        if index < EFFECTS:
            return [
                {
                    "name": "execute",
                    "args": {
                        "task_description": f"Recording effect {index}",
                        "tool_name": "RECORD_EFFECT",
                        "data": {"index": index},
                    },
                }
            ]
        return finish(f"recorded {EFFECTS} effects")

    def report(self) -> str:
        return f"recorded {self.log.turns} effects"


@pytest.fixture(autouse=True)
def _fresh_spawn_graphs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spawn_agent, "_graph_cache", {})


async def test_a_run_killed_mid_call_resumes_without_redoing_any_effect(
    fake_redis: object, memory_saver: BaseCheckpointSaver
) -> None:
    del fake_redis
    effects: list[int] = []
    in_flight = asyncio.Event()
    hang = asyncio.Event()

    @tool("RECORD_EFFECT")
    async def record_effect(index: int) -> str:
        """Record one effect."""
        effects.append(index)
        if index == KILLED_AT and not hang.is_set():
            in_flight.set()
            await hang.wait()
        return f"effect {index} recorded"

    llm = _EffectWorker()
    proxied: dict[str, BaseTool] = {"execute": execute}
    with (
        patch(
            f"{_DISPATCH}.resolve_tool",
            AsyncMock(return_value=ResolvedTool("RECORD_EFFECT", record_effect, True)),
        ),
        patch(f"{_DISPATCH}.capture"),
        patch(
            "app.agents.tools.execute.account_choice.get_account_record",
            AsyncMock(return_value=None),
        ),
    ):
        async with spawn_harness(llm, list(proxied.values()), saver=memory_saver) as harness:
            killed = asyncio.create_task(harness.spawn(TASK))
            await asyncio.wait_for(in_flight.wait(), timeout=60)
            killed.cancel()
            with pytest.raises(asyncio.CancelledError):
                await killed
            hang.set()
            await UnfinishedSubagents(harness.conversation_id).remember(
                UnfinishedSubagent(
                    subagent_id=subagent_row_id(SPAWN_CALL_ID),
                    tool_call_id=SPAWN_CALL_ID,
                    task=TASK,
                )
            )
            result = await harness.resume(hint="")
            interrupted = [
                m for m in await harness.tool_messages() if '"interrupted"' in str(m.content)
            ]

    assert result == f"recorded {EFFECTS} effects"
    assert sorted(effects) == list(range(EFFECTS)), "an effect ran twice, or never"
    assert len(interrupted) == 1, "the call cut off mid-flight was not reported as unknown"
