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
from app.agents.core.subagents.subagent_runner import subagent_row_id
from app.constants.llm import (
    LOOP_GUARD_CYCLE_MAX_PERIOD,
    LOOP_GUARD_CYCLE_REPEATS,
    LOOP_GUARD_STOP_REPEAT,
    NO_PROGRESS_SEGMENTS,
)
from shared.py.analytics.catalog.agents import StallSignal
from tests.integration.agents.spawn_run import (
    SPAWN_CALL_ID,
    ScriptedWorker,
    Turn,
    finish,
    run_spawn,
    spawn_harness,
)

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

    # Each stuck segment ends at its third identical turn, before the per-call block is reached.
    assert len(lookups) < LOOP_GUARD_STOP_REPEAT
    assert llm.log.toolless_calls == 1
    assert "<run_stalled>" in run.result
    assert "no_progress" in run.result
    assert f"signal: {StallSignal.IDENTICAL_REPEAT}" in run.result
    assert LoopingWorker().report() in run.result
    warned: list[Any] = [
        m for m in run.tool_messages if m.additional_kwargs.get("loop_guard_warned")
    ]
    assert warned, "the identical repeat was never warned in-band"


class OscillatingWorker(ScriptedWorker):
    """Flips between two lookups on every call, as a model torn between two sources does."""

    def next_turn(self) -> Turn:
        return [{"name": "look_up", "args": {"query": "AB"[self.log.turns % 2]}}]

    def report(self) -> str:
        return "I kept switching between the two sources."


class PagingWorker(ScriptedWorker):
    """Pages on past the end of a result set, every page answering the same empty result."""

    def next_turn(self) -> Turn:
        return [{"name": "fetch_page", "args": {"page": self.log.turns}}]

    def report(self) -> str:
        return "I paged past the end of the results."


class UnboundWorker(ScriptedWorker):
    """Calls a tool it was never given, with new arguments each time: nothing it does changes anything."""

    def next_turn(self) -> Turn:
        return [{"name": "missing_tool", "args": {"attempt": self.log.turns}}]

    def report(self) -> str:
        return "None of my calls went through."


#: Calls a looping run makes once stuck segments end at their cycle: well under one segment's worth.
CYCLE_BOUND = NO_PROGRESS_SEGMENTS * LOOP_GUARD_CYCLE_MAX_PERIOD * LOOP_GUARD_CYCLE_REPEATS


async def test_an_oscillating_run_is_stopped_as_an_oscillation() -> None:
    lookups: list[str] = []

    @tool
    async def look_up(query: str) -> str:
        """Look something up."""
        lookups.append(query)
        return f"source {query} says the same as last time"

    llm = OscillatingWorker()
    run = await run_spawn(llm, [look_up], "Find out the thing.")

    assert f"signal: {StallSignal.OSCILLATION}" in run.result
    assert OscillatingWorker().report() in run.result
    assert llm.log.toolless_calls == 1
    assert len(lookups) <= CYCLE_BOUND, "stuck segments ran to their step limit"


async def test_paging_that_returns_nothing_new_is_stopped_as_the_same_result() -> None:
    pages: list[int] = []

    @tool
    async def fetch_page(page: int) -> str:
        """Fetch one page of results."""
        pages.append(page)
        return "no more results"

    llm = PagingWorker()
    run = await run_spawn(llm, [fetch_page], "Read every page.")

    assert f"signal: {StallSignal.SAME_RESULT}" in run.result
    assert llm.log.toolless_calls == 1
    assert len(set(pages)) == len(pages), "the worker was meant to ask for new pages only"


async def test_a_run_whose_segments_change_nothing_is_stopped_as_no_new_state() -> None:
    @tool
    async def look_up(query: str) -> str:
        """Look something up."""
        return query

    llm = UnboundWorker()
    run = await run_spawn(llm, [look_up], "Find out the thing.")

    assert f"signal: {StallSignal.NO_NEW_STATE}" in run.result
    assert llm.log.toolless_calls == 1


#: What the executor tells the stalled spawn when it resumes it.
RESUME_HINT_TEXT = "Stop looking it up: the answer is in your brief."


class ResumableWorker(LoopingWorker):
    """Loops until its delegator's resume hint reaches it, then finishes from what it read."""

    def next_turn(self) -> Turn:
        if RESUME_HINT_TEXT in self.log.last_request:
            return finish("found it once the executor told me where to look")
        return super().next_turn()


async def test_a_stalled_spawn_is_continued_on_its_own_thread(fake_redis: object) -> None:
    del fake_redis
    lookups: list[str] = []

    @tool
    async def look_up(query: str) -> str:
        """Look something up."""
        lookups.append(query)
        return "nothing new"

    llm = ResumableWorker()
    async with spawn_harness(llm, [look_up], execution_mode="interactive") as harness:
        stalled = await harness.spawn("Find out the thing.")
        looked_up = len(lookups)
        before = await harness.tool_messages()
        resumed = await harness.resume(hint=RESUME_HINT_TEXT)
        after = await harness.tool_messages()
        again = await harness.resume(hint=RESUME_HINT_TEXT, call_id="tc-resume-2")

    assert "<run_stalled>" in stalled
    assert f'resume_subagent(subagent_id="{subagent_row_id(SPAWN_CALL_ID)}"' in stalled
    assert resumed == "found it once the executor told me where to look"
    assert after[: len(before)] == before, "the resume started a new thread"
    assert len(lookups) == looked_up, "the resume redid the lookups"
    assert "No unfinished subagent" in again, "a finished run was resumable twice"
