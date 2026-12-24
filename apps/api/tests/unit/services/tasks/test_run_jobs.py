"""A run, and the look at its playbook after it, are each queued once however often they are asked for."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest

from app.services.tasks.engine import jobs
from app.services.tasks.engine.jobs import enqueue_learning, enqueue_run


@pytest.fixture
def queued() -> Iterator[AsyncMock]:
    with (
        patch.object(jobs, "enqueue_worker_job", AsyncMock()) as enqueue,
        patch.object(jobs.RedisPoolManager, "get_pool", AsyncMock(return_value="pool")),
    ):
        yield enqueue


async def test_a_run_is_queued_under_its_own_id_on_the_queue_it_is_given(queued: AsyncMock) -> None:
    await enqueue_run("r1", "slow")

    queued.assert_awaited_once_with(
        "pool", "execute_task_run", "r1", _job_id="task_run:r1", _queue_name="slow"
    )


async def test_the_look_at_a_playbook_is_queued_under_its_runs_id(queued: AsyncMock) -> None:
    await enqueue_learning("r1")

    queued.assert_awaited_once_with("pool", "learn_playbook", "r1", _job_id="learn_playbook:r1")
