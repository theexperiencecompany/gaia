"""A worker run is bounded by its progress, never by a step count.

Real: the executor's spawner, the spawn graph and its middleware (summarization, compaction,
loop guard, accounting) and the subagent runner's segment loop. Replaced: the model (a
ScriptedWorker), the tools, and the context, store, checkpointer and workspace seams.
Not exercised: a real model's choices, a real Postgres checkpointer.
"""

import asyncio
from collections.abc import AsyncIterator
from itertools import pairwise
from typing import Any
from unittest.mock import patch

from langchain_core.messages import BaseMessage, SystemMessage
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.tools import tool
from pydantic import PrivateAttr
import pytest

from app.agents.core.subagents import spawn_agent
from app.agents.middleware.factory import ContextOptions
from app.agents.tools.execute.resolver import ResolvedTool
from app.constants.llm import LOOP_GUARD_STOP_REPEAT
from app.models.execute_models import ToolEffect
from tests.integration.agents.spawn_run import (
    ScriptedWorker,
    SpawnRun,
    Turn,
    finish,
    run_spawn,
)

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


#: Worker calls a summary needs to see made before it answers: a real one takes about three.
CALLS_WHILE_SUMMARIZING = 2


class SlowSummaryWorker(EffectWorker):
    """Its summaries answer only once the run has made more calls, so a run that waits for one stalls."""

    _stalled: int = PrivateAttr(default=0)
    _called: asyncio.Condition = PrivateAttr(default_factory=asyncio.Condition)

    @property
    def stalled(self) -> int:
        return self._stalled

    async def _astream(
        self, messages: list[BaseMessage], *args: Any, **kwargs: Any
    ) -> AsyncIterator[ChatGenerationChunk]:
        if not isinstance(messages[0], SystemMessage):
            wanted = len(self.log.request_tokens) + CALLS_WHILE_SUMMARIZING
            try:
                async with asyncio.timeout(1), self._called:
                    await self._called.wait_for(lambda: len(self.log.request_tokens) >= wanted)
            except TimeoutError:
                self._stalled += 1
        async for chunk in super()._astream(messages, *args, **kwargs):
            yield chunk
        async with self._called:
            self._called.notify_all()


async def test_a_long_run_keeps_working_while_its_history_is_summarized() -> None:
    @tool
    async def record_effect(index: int) -> str:
        """Save one record."""
        return f"record {index} saved\n" + f"{index:04d} " * (EFFECT_OUTPUT_CHARS // 5)

    llm = SlowSummaryWorker()
    run = await run_spawn(
        llm, [record_effect], "Save records 0 to 59, one per call.", context_tokens=PREFIX_TOKENS
    )

    assert run.result == f"recorded {EFFECTS} effects"
    assert llm.log.fold_points
    assert llm.stalled == 0, "the run waited for a summary instead of working on"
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

    # Its turns repeat, so each segment ends stuck before the repeat block is ever reached.
    assert len(lookups) < LOOP_GUARD_STOP_REPEAT
    assert llm.log.toolless_calls == 1
    assert "<run_stalled>" in run.result
    assert "no_progress" in run.result
    assert LoopingWorker().report() in run.result


#: The thread the run reads first and asks for again once a fold took the answer away.
THREAD = "t1"


class RereadingWorker(ScriptedWorker):
    """Reads a thread, does enough work to fold that read away, reads it again, then finishes."""

    #: The work between the two reads, big enough to fold the first read away.
    between: str

    def next_turn(self) -> Turn:
        turn = self.log.turns
        if turn in (0, EFFECTS + 1):
            return [{"name": "fetch_thread", "args": {"thread_id": THREAD}}]
        if turn <= EFFECTS:
            return [{"name": self.between, "args": {"index": turn}}]
        return finish("triaged the thread")

    def report(self) -> str:
        return "partial: triage unfinished"


#: The tools a rereading run may call; only fetch_thread and read_record only read.
_READ_TOOLS = frozenset({"fetch_thread", "read_record"})


async def _reread_run(between: str) -> tuple[RereadingWorker, list[str], SpawnRun]:
    """Run a triage that reads t1, folds it away with work done by between, and reads t1 again."""
    fetches: list[str] = []

    @tool
    async def fetch_thread(thread_id: str) -> str:
        """Fetch one mail thread."""
        fetches.append(thread_id)
        return f"thread {thread_id}: Ana asks for the invoice"

    @tool
    async def read_record(index: int) -> str:
        """Read one record."""
        return f"record {index}\n" + f"{index:04d} " * (EFFECT_OUTPUT_CHARS // 5)

    @tool
    async def record_effect(index: int) -> str:
        """Save one record."""
        return f"record {index} saved\n" + f"{index:04d} " * (EFFECT_OUTPUT_CHARS // 5)

    async def effect(resolved: ResolvedTool) -> ToolEffect:
        return ToolEffect.READ if resolved.name in _READ_TOOLS else ToolEffect.WRITE

    llm = RereadingWorker(between=between)
    tools = {t.name: t for t in (fetch_thread, read_record, record_effect)}

    async def resolve(_user_id: str | None, name: str) -> ResolvedTool:
        return ResolvedTool(name, tools[name], False)

    # create: on the base this regression is proven against, the guard never asked.
    with (
        patch("app.agents.middleware.loop_guard.tool_effect", effect, create=True),
        patch("app.agents.middleware.loop_guard.find_tool", resolve, create=True),
    ):
        run = await run_spawn(llm, list(tools.values()), "Triage thread t1.")
    return llm, fetches, run


@pytest.mark.regression
async def test_a_read_a_fold_took_away_is_answered_from_the_run_and_the_run_completes() -> None:
    """Regression: after a fold the run re-fetched data it had, and the repeat guard blocked it."""
    llm, fetches, run = await _reread_run("read_record")

    reread = next(m for m in reversed(run.tool_messages) if m.name == "fetch_thread")
    assert llm.log.fold_points, "the run never folded, so the first read was never taken away"
    assert fetches == [THREAD], "the read the run already had was fetched again"
    assert reread.status == "success"
    assert str(reread.content).startswith(f"thread {THREAD}: Ana asks for the invoice")
    assert "already ran earlier in this run" in str(reread.content)
    assert run.result == "triaged the thread"


async def test_a_read_after_the_run_wrote_is_fetched_again_not_answered_stale() -> None:
    llm, fetches, run = await _reread_run("record_effect")

    reread = next(m for m in reversed(run.tool_messages) if m.name == "fetch_thread")
    assert llm.log.fold_points, "the run never folded, so the first read was never taken away"
    assert fetches == [THREAD, THREAD]
    assert "already ran earlier in this run" not in str(reread.content)
    assert run.result == "triaged the thread"
