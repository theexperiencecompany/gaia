"""A run whose process died is continued from what it wrote down before its first step."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, patch

import fakeredis
import pytest

from app.agents.core.background import executor_runner as er
from app.agents.core.background.run_recovery import (
    forget_run,
    lost_run,
    remember_run,
)
from app.agents.core.background.session import ExecutorRun, RunKind
from app.constants.cache import EXECUTOR_RECOVERY_TTL, MAX_EXECUTOR_RECOVERIES
from app.db.redis import redis_cache
from app.models.agent_config import ExecutorRunItem
from app.models.user_models import AuthenticatedUser
from app.workers.tasks import executor_tasks
from tests.helpers import last_await

pytestmark = pytest.mark.unit

ITEM: ExecutorRunItem = {"task": "file it", "task_id": "t1", "resumes": True}


@pytest.fixture(autouse=True)
async def redis() -> AsyncIterator[Any]:
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    with patch.object(redis_cache, "redis", client):
        yield client
    await client.aclose()


def _run(task_id: str | None) -> ExecutorRun:
    return ExecutorRun(
        stream_id="s1",
        conversation_id="c1",
        user=AuthenticatedUser(user_id="u1"),
        kind=RunKind.LIVE,
        task_id=task_id,
        user_message_id=None,
    )


@pytest.mark.parametrize("task_id", ["t1", None])
async def test_a_run_can_be_continued_from_before_its_first_step_until_it_ends(
    redis: Any, task_id: str | None
) -> None:
    during: list[ExecutorRunItem | None] = []

    async def run_it(*_: object) -> None:
        during.append(await lost_run("c1", task_id or ""))
        (key,) = await redis.keys("*")
        assert 0 < await redis.ttl(key) <= EXECUTOR_RECOVERY_TTL

    with patch.object(er, "_run_executor", run_it):
        await er.run_executor_background(_run(task_id), "file it", {"user_id": "u1"})

    (item,) = during
    assert item is not None
    assert (item["task"], item["task_id"], item["resumes"]) == ("file it", task_id, True)
    assert (item["paused_stream_id"], item["configurable"]) == ("s1", {"user_id": "u1"})
    assert await redis.keys("*") == []


async def test_a_paused_run_stays_kept_for_a_crash_before_its_continuation_starts() -> None:
    with (
        patch.object(er, "_run_executor", AsyncMock(return_value=er.RunCut.PAUSED)),
        patch.object(er, "queue_continuation", new_callable=AsyncMock) as queued,
    ):
        await er.run_executor_background(_run("t1"), "file it", {})

    assert last_await(queued).args == ("c1", await lost_run("c1", "t1"))


async def test_a_stop_that_lands_before_the_run_is_written_down_still_hands_it_on() -> None:
    stopping = asyncio.Event()
    stopping.set()
    with (
        patch.object(er, "shutdown_requested", return_value=stopping),
        patch.object(er, "remember_run", AsyncMock(side_effect=asyncio.CancelledError)),
        patch.object(er, "queue_continuation", new_callable=AsyncMock) as queued,
    ):
        cut = await er.run_executor_background(_run("t1"), "file it", {})

    assert cut is er.RunCut.PAUSED
    assert last_await(queued).args[1]["task"] == "file it"


async def test_a_run_that_takes_down_every_process_running_it_is_given_up(redis: Any) -> None:
    await remember_run("c1", "t1", ITEM)
    with patch.object(er, "queue_continuation", new_callable=AsyncMock) as queued:
        for _ in range(MAX_EXECUTOR_RECOVERIES):
            assert await er.continue_lost_run("c1", "t1")
            # Its continuation starts, and writes down anew how to go on.
            await remember_run("c1", "t1", ITEM)
        (key,) = await redis.keys("*")
        assert 0 < await redis.ttl(key) <= EXECUTOR_RECOVERY_TTL

        assert not await er.continue_lost_run("c1", "t1")
    assert queued.await_count == MAX_EXECUTOR_RECOVERIES
    assert await redis.keys("*") == []


async def test_a_queue_that_is_down_takes_no_chance_from_the_run() -> None:
    await remember_run("c1", "t1", ITEM)
    down = AsyncMock(side_effect=ConnectionError)
    with patch.object(er, "queue_continuation", down):
        for _ in range(MAX_EXECUTOR_RECOVERIES + 1):
            with pytest.raises(ConnectionError):
                await er.continue_lost_run("c1", "t1")

    assert await lost_run("c1", "t1") == ITEM


async def test_a_run_with_an_outcome_or_never_written_down_is_not_continued() -> None:
    await remember_run("c1", "t1", ITEM)
    await forget_run("c1", "t1")

    with patch.object(er, "queue_continuation", new_callable=AsyncMock) as queued:
        assert not await er.continue_lost_run("c1", "t1")
        assert not await er.continue_lost_run("c1", "never")
    queued.assert_not_awaited()


async def test_a_lost_run_is_queued_as_a_stopping_process_would_queue_it() -> None:
    await remember_run("c1", "t1", ITEM)
    with patch.object(er, "queue_continuation", new_callable=AsyncMock) as queued:
        assert await er.continue_lost_run("c1", "t1")
    assert last_await(queued).args == ("c1", ITEM)


async def test_a_continuation_queued_twice_leaves_the_running_one_alone(redis: Any) -> None:
    """The second would wait its turn, then end the work the first was still doing."""
    await redis.set("executor:busy:c1", "s2:t1", ex=1800)
    await redis.set("executor:alive:c1:t1", "s2:t1", ex=60)
    with (
        patch.object(executor_tasks, "queue_continuation", new_callable=AsyncMock) as queued,
        patch.object(executor_tasks, "end_paused_work", new_callable=AsyncMock) as ended,
    ):
        assert await executor_tasks.continue_executor_run({}, "c1", ITEM, 3) == (
            "continuation_running:t1"
        )
    queued.assert_not_awaited()
    ended.assert_not_awaited()
