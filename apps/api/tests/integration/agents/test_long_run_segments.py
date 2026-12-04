"""A worker run is bounded by its progress, never by a step count.

Real: the executor's spawner, the spawn graph and its middleware (summarization, compaction,
loop guard, accounting) and the subagent runner's segment loop. Replaced: the model (a
ScriptedWorker), the tools, and the context, store, checkpointer and workspace seams.
Not exercised: a real model's choices, a real Postgres checkpointer.
"""

from typing import Any

from langchain_core.tools import tool
import pytest

from app.agents.core.subagents import spawn_agent
from app.constants.llm import LOOP_GUARD_STOP_REPEAT
from tests.integration.agents.spawn_run import ScriptedWorker, Turn, finish, run_spawn

#: Distinct side effects the long run makes: about 120 supersteps against the spawn's 30.
EFFECTS = 60
#: A worker call's context bound: the 64k fold trigger plus one tool output.
MAX_REQUEST_TOKENS = 94_000
#: Bytes each effect returns, so the run's history passes the fold trigger several times over.
EFFECT_OUTPUT_CHARS = 6_000


@pytest.fixture(autouse=True)
def _fresh_spawn_graphs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spawn_agent, "_graph_cache", {})


class EffectWorker(ScriptedWorker):
    """Makes EFFECTS distinct calls, one per turn, then finishes."""

    def next_turn(self) -> Turn:
        if self.log.turns < EFFECTS:
            return [{"name": "record_effect", "args": {"index": self.log.turns}}]
        return finish(f"recorded {EFFECTS} effects")

    def report(self) -> str:
        return f"partial: recorded {self.log.turns} effects"


class LoopingWorker(ScriptedWorker):
    """Issues the same lookup on every tool-bound call, as a stuck model does."""

    def next_turn(self) -> Turn:
        return [{"name": "look_up", "args": {"query": "the same thing"}}]

    def report(self) -> str:
        return "I kept looking up the same thing and found nothing new."


async def test_run_needing_four_times_the_cap_completes() -> None:
    effects: list[int] = []

    @tool
    async def record_effect(index: int) -> str:
        """Save one record."""
        effects.append(index)
        return f"record {index} saved\n" + f"{index:04d} " * (EFFECT_OUTPUT_CHARS // 5)

    llm = EffectWorker()
    run = await run_spawn(llm, [record_effect], "Save records 0 to 59, one per call.")

    assert run.result == f"recorded {EFFECTS} effects"
    assert effects == list(range(EFFECTS))
    assert not llm.log.saw_wrap_up
    assert llm.log.folds > 0, "the run never folded, so its context bound was not exercised"
    assert max(llm.log.request_tokens) <= MAX_REQUEST_TOKENS


async def test_looping_run_is_stopped_and_surfaced() -> None:
    lookups: list[str] = []

    @tool
    async def look_up(query: str) -> str:
        """Look something up."""
        lookups.append(query)
        return "nothing new"

    llm = LoopingWorker()
    run = await run_spawn(llm, [look_up], "Find out the thing.", execution_mode="interactive")

    assert len(lookups) == LOOP_GUARD_STOP_REPEAT - 1
    assert llm.log.toolless_calls == 1
    assert "<run_stalled>" in run.result
    assert "no_progress" in run.result
    assert LoopingWorker().report() in run.result
    blocked: list[Any] = [
        m for m in run.tool_messages if m.additional_kwargs.get("loop_guard_stopped")
    ]
    assert blocked, "the identical repeat was never blocked"
