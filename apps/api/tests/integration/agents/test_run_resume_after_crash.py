"""A run killed mid-call resumes on its own thread without acting twice (T4a).

Real: the executor's spawner and the spawn graph with its middleware, the execute proxy and
its per-call effect claims, the subagent runner, the resume path, and the checkpointer
(Postgres under USE_REAL_SERVICES=1, in-memory otherwise). Replaced: the model, the effect
tool behind the proxy, and the context and store seams. Not exercised: a real process death
(the run's task is cancelled mid-call); the resume is the runner's resume_subagent, called
here as delegation calls it after a crash.
"""

import asyncio
from unittest.mock import AsyncMock, patch

from langchain_core.tools import BaseTool, tool
from langgraph.checkpoint.base import BaseCheckpointSaver
import pytest

from app.agents.core.subagents import spawn_agent
from app.agents.core.subagents.subagent_runner import execute_subagent_stream, resume_subagent
from app.agents.tools.execute.execute_tool import execute
from app.agents.tools.execute.resolver import ResolvedTool
from app.models.agent_models import agent_configurable
from tests.integration.agents.spawn_run import (
    SPAWN_CALL_ID,
    SPAWN_THREAD_ID,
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
    # A real Postgres checkpointer outlives a run: start the spawn's thread empty.
    await memory_saver.adelete_thread(SPAWN_THREAD_ID)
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
    resolved = AsyncMock(return_value=ResolvedTool("RECORD_EFFECT", record_effect, True))
    with (
        patch(f"{_DISPATCH}.resolve_tool", resolved),
        # The approval gate reads the same tool behind the execute proxy.
        patch("app.services.hil.policy.resolve_tool", resolved),
        patch(f"{_DISPATCH}.capture"),
        patch(
            "app.agents.tools.execute.account_choice.get_account_record",
            AsyncMock(return_value=None),
        ),
    ):
        async with spawn_harness(llm, list(proxied.values()), saver=memory_saver) as harness:
            killed = asyncio.create_task(harness.spawn(TASK))
            try:
                await asyncio.wait_for(in_flight.wait(), timeout=60)
            finally:
                # Cancelled on every exit, so no spawn outlives the patches it runs under.
                killed.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await killed
            hang.set()
            # As delegation resumes a run after a crash: its own thread, no new input.
            delegation = await harness.spawner.build_delegation(
                task=TASK,
                context="",
                parent_configurable=agent_configurable(harness.config),
                tool_call_id=SPAWN_CALL_ID,
                inherited_tool_names=None,
            )
            resumed = await execute_subagent_stream(ctx=resume_subagent(delegation.ctx))
            result = resumed.text
            interrupted = [
                m for m in await harness.tool_messages() if '"interrupted"' in str(m.content)
            ]

    assert result == f"recorded {EFFECTS} effects"
    assert sorted(effects) == list(range(EFFECTS)), "an effect ran twice, or never"
    assert len(interrupted) == 1, "the call cut off mid-flight was not reported as unknown"
