"""A worker run is bounded by its progress, never by a step count.

Real: the executor's spawner, the spawn graph and its middleware (summarization, compaction,
loop guard, accounting) and the subagent runner's segment loop. Replaced: the model (a
ScriptedWorker), the tools, and the context, store, checkpointer and workspace seams.
Not exercised: a real model's choices, a real Postgres checkpointer.
"""

from itertools import pairwise
from typing import Any

from langchain_core.tools import tool
import pytest

from app.agents.core.subagents import spawn_agent
from app.agents.middleware.factory import ContextOptions
from app.constants.llm import LOOP_GUARD_STOP_REPEAT
from tests.integration.agents.spawn_run import ScriptedWorker, Turn, finish, run_spawn

#: Distinct side effects the long run makes: about 120 supersteps against the spawn's 30.
EFFECTS = 60
#: Bytes each effect returns, so the run's history passes the fold trigger several times over.
EFFECT_OUTPUT_CHARS = 6_000
EFFECT_TOKENS = EFFECT_OUTPUT_CHARS // 4
#: Prod's fixed prefix (prompt slots, tool schemas, brief), which no fold can remove.
PREFIX_TOKENS = 47_000
#: The spawn's own system prompt and task, on top of the padded prefix.
SPAWN_PROMPT_TOKENS = 2_000
#: The worker stack's own fold bounds, read through its options so any version of them is tested.
(_, FOLD_TRIGGER_TOKENS), (_, FOLD_KEEP_TOKENS) = (
    ContextOptions().summarization_trigger,
    ContextOptions().summarization_keep,
)
#: A worker call's context bound: the fixed prefix, the history trigger and one tool output.
MAX_REQUEST_TOKENS = PREFIX_TOKENS + SPAWN_PROMPT_TOKENS + FOLD_TRIGGER_TOKENS + EFFECT_TOKENS
#: Each fold frees at least the trigger less the kept tail, so the run folds at most this often.
MAX_FOLDS = EFFECTS * EFFECT_TOKENS // (FOLD_TRIGGER_TOKENS - FOLD_KEEP_TOKENS) + 1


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


@pytest.mark.regression
async def test_run_needing_four_times_the_cap_completes() -> None:
    """Regression: a 47K prefix counted toward the fold trigger refolded on every call (trace 55fde632)."""
    effects: list[int] = []

    @tool
    async def record_effect(index: int) -> str:
        """Save one record."""
        effects.append(index)
        return f"record {index} saved\n" + f"{index:04d} " * (EFFECT_OUTPUT_CHARS // 5)

    llm = EffectWorker()
    run = await run_spawn(
        llm, [record_effect], "Save records 0 to 59, one per call.", context_tokens=PREFIX_TOKENS
    )

    assert run.result == f"recorded {EFFECTS} effects"
    assert effects == list(range(EFFECTS))
    assert not llm.log.saw_wrap_up
    folds = llm.log.fold_points
    assert folds, "the run never folded, so its context bound was not exercised"
    assert len(folds) <= MAX_FOLDS, folds
    assert all(later - earlier > 1 for earlier, later in pairwise(folds)), folds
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
