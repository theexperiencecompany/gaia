"""A run whose process died is continued from what it wrote down before its first step."""

from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, patch

import fakeredis
import pytest

from app.agents.core.background import executor_runner as er
from app.agents.core.background.run_recovery import (
    forget_run,
    note_run_started,
    remember_run,
    run_started,
    take_lost_run,
)
from app.constants.cache import EXECUTOR_RECOVERY_TTL, MAX_EXECUTOR_RECOVERIES
from app.db.redis import redis_cache
from app.models.agent_config import ExecutorRunItem
from app.workers.tasks import executor_tasks
from tests.helpers import last_await

pytestmark = pytest.mark.unit

ITEM: ExecutorRunItem = {"task": "file it", "task_id": "t1", "resumes": False}


@pytest.fixture(autouse=True)
async def redis() -> AsyncIterator[Any]:
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    with patch.object(redis_cache, "redis", client):
        yield client
    await client.aclose()


async def test_a_run_that_took_its_task_resumes_and_one_that_had_not_starts_over() -> None:
    await remember_run("c1", "t1", ITEM)
    assert await take_lost_run("c1", "t1") == ITEM

    await note_run_started("c1", "t1")
    assert await take_lost_run("c1", "t1") == {**ITEM, "resumes": True}


async def test_a_continuation_that_dies_before_its_first_step_still_resumes(redis: Any) -> None:
    """Its thread already holds the task from the run it continues."""
    await remember_run("c1", "t1", ITEM)
    await note_run_started("c1", "t1")
    await remember_run("c1", "t1", {**ITEM, "paused_stream_id": "s2"})

    assert await run_started("c1", "t1")
    assert await take_lost_run("c1", "t1") == {**ITEM, "paused_stream_id": "s2", "resumes": True}
    (key,) = await redis.keys("*")
    assert 0 < await redis.ttl(key) <= EXECUTOR_RECOVERY_TTL


async def test_a_run_that_takes_down_every_process_running_it_is_given_up(redis: Any) -> None:
    await remember_run("c1", "t1", ITEM)
    for _ in range(MAX_EXECUTOR_RECOVERIES):
        assert await take_lost_run("c1", "t1") is not None

    assert await take_lost_run("c1", "t1") is None
    assert await redis.keys("*") == []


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
