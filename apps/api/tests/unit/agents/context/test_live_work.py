"""The comms turn-start sections for work running beside the chat (the background executor) and outside it.

The executor block is how comms knows whether its background work is really
running. It reads the busy lock, the holder's liveness and the background
subagents over a real (fake) Redis, so these tests pin the states the lock can
actually be in:

* a live holder reads as running;
* a holder whose process died reads NOT running (it once read "STILL RUNNING"
  for the lock's whole 30-minute TTL, so a retry was answered "already on it");
* no holder reads "nothing is running", so a stale hand-off in history is never
  taken as live work.
"""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import fakeredis.aioredis
import pytest
from tests.helpers import captured_wide_event
from tests.unit.services.browser.conftest import record

from app.agents.context import live_work
from app.agents.context.live_work import (
    ASKED_ABOUT_BROWSERS,
    build_chat_browsers_block,
    build_executor_status_block,
    build_running_elsewhere_block,
)
from app.agents.context.section_context import ExecutionMode, SectionContext
from app.agents.context.tiers import AgentTier
from app.agents.core.background.executor_queue import (
    build_lock_value,
    hold_run_alive,
    read_executor_activity,
)
from app.agents.core.background.running_registry import RunningSubagents
from app.constants.cache import (
    EXECUTOR_BUSY_PREFIX,
    EXECUTOR_BUSY_TTL,
    EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS,
)
from app.constants.log_tags import LogTag
from app.models.agent_models import RunningSubagent
from app.models.executor_activity_models import ExecutorActivitySnapshot
from app.services.browser.store import save_record
from app.services.conversation.running_work import RunningWork
from app.services.hil.when import UserClock

pytestmark = pytest.mark.unit

CONV = "conv-1"
USER = "user-1"
LOCK_KEY = f"{EXECUTOR_BUSY_PREFIX}{CONV}"
IDLE_TEXT = (
    "No background work is running in this chat right now. Every earlier hand-off in this chat has "
    "finished or stopped, even one whose result you have not seen."
)


def _ctx(
    *,
    conversation_id: str | None = CONV,
    user_id: str | None = USER,
    source: str | None = None,
    execution_mode: ExecutionMode = "interactive",
    user_timezone: str | None = None,
) -> SectionContext:
    return SectionContext(
        tier=AgentTier.COMMS,
        conversation_id=conversation_id,
        user_id=user_id,
        source=source,
        execution_mode=execution_mode,
        user_timezone=user_timezone,
    )


# ── Background executor ──────────────────────────────────────────────


async def _hold_live_lock(client: fakeredis.aioredis.FakeRedis, task_id: str) -> None:
    value = build_lock_value("s1", task_id)
    await client.set(LOCK_KEY, value, ex=EXECUTOR_BUSY_TTL)
    await hold_run_alive(CONV, value)


async def _hold_dead_lock(client: fakeredis.aioredis.FakeRedis, task_id: str) -> None:
    """Hold a lock older than a holder takes to start renewing, with no liveness: its process died."""
    age = EXECUTOR_DEAD_HOLDER_MIN_AGE_SECONDS + 5
    await client.set(LOCK_KEY, build_lock_value("s1", task_id), ex=EXECUTOR_BUSY_TTL - age)


async def _claim_subagent(subagent_id: str) -> None:
    await RunningSubagents(CONV).claim(
        RunningSubagent(
            subagent_id=subagent_id,
            subagent_thread_id=f"t-{subagent_id}",
            integration_id="gmail",
            agent_name="gmail_agent",
            task_summary="archive promos",
            started_at="2026-10-12T10:00:00+00:00",
            stream_id="s-sub",
            dispatched_by="s1",
        )
    )


async def test_a_live_run_reads_as_running(fake_redis: fakeredis.aioredis.FakeRedis) -> None:
    await _hold_live_lock(fake_redis, "task-123")

    block = await build_executor_status_block(_ctx())

    assert "running right now (task_id: task-123)" in block
    assert "has not arrived" in block


@pytest.mark.regression
async def test_a_dead_holder_reads_as_not_running(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await _hold_dead_lock(fake_redis, "task-7")

    block = await build_executor_status_block(_ctx())

    assert "No background work is running" in block
    assert "task-7" in block
    assert "stopped before it finished" in block


@pytest.mark.regression
async def test_no_holder_reads_as_every_handoff_ended(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    assert await build_executor_status_block(_ctx()) == IDLE_TEXT


async def test_every_status_states_facts_and_leaves_the_call_to_comms(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    # The comms prompt explains how call_executor behaves; the block only says what is true now.
    idle = await build_executor_status_block(_ctx())
    await _hold_dead_lock(fake_redis, "task-1")
    dead = await build_executor_status_block(_ctx())
    await _hold_live_lock(fake_redis, "task-1")
    running = await build_executor_status_block(_ctx())

    assert len({idle, dead, running}) == 3
    for block in (idle, dead, running):
        assert "do not" not in block.lower()
        assert "call_executor" not in block


async def test_background_subagents_still_working_read_as_running(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await _claim_subagent("sa-1")

    block = await build_executor_status_block(_ctx())

    assert block.startswith("Background work is running right now")


async def test_a_holder_without_a_task_id_is_named_unknown(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await _hold_live_lock(fake_redis, "")

    assert "(task_id: unknown)" in await build_executor_status_block(_ctx())


async def test_progress_is_appended_only_while_the_run_holds_the_lock(
    fake_redis: fakeredis.aioredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Progress content is pinned in test_executor_progress; here, only that the block carries it.
    monkeypatch.setattr(live_work, "describe_progress", lambda _progress: "searched the inbox")
    await _hold_live_lock(fake_redis, "task-1")

    running = await build_executor_status_block(_ctx())
    await fake_redis.delete(LOCK_KEY)
    await _claim_subagent("sa-1")
    subagent_only = await build_executor_status_block(_ctx())

    assert running.endswith("What it has done so far:\nsearched the inbox")
    assert subagent_only.startswith("Background work is running right now")
    assert "done so far" not in subagent_only


async def test_the_lock_and_the_subagent_registry_are_read_together(
    fake_redis: fakeredis.aioredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Each read waits for the other to start, so reading them one after the other never finishes.
    started = {"lock": asyncio.Event(), "registry": asyncio.Event()}
    read_registry = RunningSubagents.live

    async def lock(conversation_id: str) -> ExecutorActivitySnapshot:
        started["lock"].set()
        await started["registry"].wait()
        return await read_executor_activity(conversation_id)

    async def registry(self: RunningSubagents) -> list[RunningSubagent]:
        started["registry"].set()
        await started["lock"].wait()
        return await read_registry(self)

    monkeypatch.setattr(live_work, "read_executor_activity", lock)
    monkeypatch.setattr(RunningSubagents, "live", registry)

    block = await asyncio.wait_for(build_executor_status_block(_ctx()), timeout=1)

    assert block == IDLE_TEXT


async def test_a_chat_without_a_conversation_gets_no_status(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await _hold_live_lock(fake_redis, "task-1")

    assert await build_executor_status_block(_ctx(conversation_id=None)) == ""


@pytest.mark.parametrize(
    ("target", "attr"),
    [(live_work, "read_executor_activity"), (RunningSubagents, "live")],
    ids=["busy-lock", "subagent-registry"],
)
async def test_a_failing_status_read_yields_nothing_and_says_why(
    fake_redis: fakeredis.aioredis.FakeRedis,
    monkeypatch: pytest.MonkeyPatch,
    target: object,
    attr: str,
) -> None:
    monkeypatch.setattr(target, attr, AsyncMock(side_effect=ConnectionError("down")))

    async with captured_wide_event() as event:
        block = await build_executor_status_block(_ctx())

    assert block == ""
    [logged] = [e for e in event["errors"] if "Executor status unavailable" in e["msg"]]
    assert logged["msg"] == f"{LogTag.AGENT} Executor status unavailable"
    assert logged["error_type"] == "ConnectionError"


# ── Work running outside the chat ────────────────────────────────────


def _running(work_id: str, name: str, *, awaits_approval: bool = False) -> RunningWork:
    return RunningWork(
        id=work_id,
        conversation_id=f"c-{work_id}",
        name=name,
        started_at=datetime(2026, 1, 5, 8, tzinfo=UTC),
        awaits_approval=awaits_approval,
    )


def _elsewhere(monkeypatch: pytest.MonkeyPatch, *running: RunningWork) -> AsyncMock:
    # A moment in another year names it, so the year this runs in must not matter.
    now = datetime(2026, 1, 20, 9, tzinfo=UTC)
    monkeypatch.setattr(UserClock, "current", lambda tz: UserClock(tz, now))
    read = AsyncMock(return_value=list(running))
    monkeypatch.setattr(live_work, "running_elsewhere", read)
    return read


async def test_work_outside_the_chat_is_listed_with_what_tells_it_apart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read = _elsewhere(
        monkeypatch,
        _running("f1", 'workflow "Morning digest"'),
        _running("t1", 'to-do "Watch the deploy"', awaits_approval=True),
    )

    block = await build_running_elsewhere_block(_ctx())

    assert block == (
        "Running for them outside this chat right now:\n"
        '- id=f1 | workflow "Morning digest" | started Mon 5 Jan 8 am\n'
        '- id=t1 | to-do "Watch the deploy" | started Mon 5 Jan 8 am'
        " | waiting for their approval\n"
        f"{live_work.WHICH_ONE_TO_STOP}"
    )
    read.assert_awaited_once_with(USER, CONV)


async def test_a_start_is_told_in_the_users_own_time(monkeypatch: pytest.MonkeyPatch) -> None:
    _elsewhere(monkeypatch, _running("f1", 'workflow "Morning digest"'))

    block = await build_running_elsewhere_block(_ctx(user_timezone="Asia/Kolkata"))

    # The only one running needs no choosing, so the list ends on it.
    assert block.endswith("started Mon 5 Jan 1:30 pm")


async def test_nothing_running_elsewhere_costs_the_turn_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _elsewhere(monkeypatch)

    assert await build_running_elsewhere_block(_ctx()) == ""


@pytest.mark.parametrize(
    "ctx",
    [
        _ctx(execution_mode="background"),
        _ctx(source="mcp"),
        _ctx(user_id=None),
        _ctx(conversation_id=None),
    ],
    ids=["nobody-to-ask", "an-outside-app", "no-user", "no-conversation"],
)
async def test_a_turn_with_no_one_to_stop_it_for_is_told_nothing(
    monkeypatch: pytest.MonkeyPatch, ctx: SectionContext
) -> None:
    _elsewhere(monkeypatch, _running("f1", 'workflow "Morning digest"'))

    assert await build_running_elsewhere_block(ctx) == ""


async def test_a_failed_read_of_running_work_yields_nothing_and_says_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(live_work, "running_elsewhere", AsyncMock(side_effect=ConnectionError()))

    async with captured_wide_event() as event:
        block = await build_running_elsewhere_block(_ctx())

    assert block == ""
    [logged] = event["errors"]
    assert logged["msg"] == f"{LogTag.AGENT} Work running elsewhere unavailable"
    assert logged["error_type"] == "ConnectionError"


async def test_a_turn_is_told_the_chats_open_browsers(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await save_record("conv-browsers", record("s1"))

    block = await build_chat_browsers_block(_ctx(conversation_id="conv-browsers"))

    assert "- main: Buy the cart | open where the last run left it" in block
    assert block.endswith(ASKED_ABOUT_BROWSERS)


async def test_only_the_chat_agent_is_told_to_answer_from_the_list(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await save_record("conv-browsers", record("s1"))
    ctx = replace(_ctx(conversation_id="conv-browsers"), tier=AgentTier.EXECUTOR)

    assert (await build_chat_browsers_block(ctx)).endswith("| open where the last run left it")


async def test_browsers_that_cannot_be_read_cost_the_turn_nothing_but_are_logged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def down(conversation_id: str) -> str:
        raise ConnectionError("redis is down")

    monkeypatch.setattr(live_work, "describe_chat_browsers", down)

    async with captured_wide_event() as event:
        assert await build_chat_browsers_block(_ctx()) == ""
    assert [error["error_type"] for error in event["errors"]] == ["ConnectionError"]


async def test_a_turn_with_no_conversation_has_no_browsers() -> None:
    assert await build_chat_browsers_block(_ctx(conversation_id=None)) == ""
