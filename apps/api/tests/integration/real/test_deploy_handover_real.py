"""A deploy on real Redis: two servers' queue workers side by side, the old one stopping."""

import asyncio
from collections.abc import AsyncIterator, Mapping
from typing import Any
from uuid import uuid4

from arq.connections import ArqRedis, create_pool
from arq.worker import Worker, func
import pytest

from app.utils.background_tasks import drain_background_tasks
from app.workers import queue_workers
from app.workers.config.worker_settings import WorkerSettings
from tests._harness.waits import quiet

# arq closes its pool through redis-py's old name.
pytestmark = pytest.mark.filterwarnings("ignore:Call to deprecated close:DeprecationWarning")


class _Journal:
    """What the servers did, in order, and a way to wait for one line of it."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self._wrote = asyncio.Condition()

    async def write(self, line: str) -> None:
        async with self._wrote:
            self.lines.append(line)
            self._wrote.notify_all()

    async def until(self, line: str) -> None:
        async with asyncio.timeout(10), self._wrote:
            await self._wrote.wait_for(lambda: line in self.lines)


class _Server:
    """One backend process's queue worker, which notes the jobs it starts and ends."""

    def __init__(self, name: str, queue: str, journal: _Journal, hold: asyncio.Event) -> None:
        async def job(ctx: Mapping[str, object], label: str) -> str:
            await journal.write(f"{name} starts {label}")
            if label == "long":
                await hold.wait()
            await journal.write(f"{name} ends {label}")
            return label

        self.ctx: dict[str, Any] = {}
        self._build = lambda: queue_workers.queue_worker(queue, [func(job, name="job")], max_jobs=5)

    def start(self) -> None:
        def build() -> Worker:
            worker = self._build()
            worker.poll_delay_s = 0.02
            return worker

        queue_workers.start_queue_workers(self.ctx, [build])

    async def stop(self, grace: float) -> int:
        queue_workers.pause_queue_workers(self.ctx)
        cut = await drain_background_tasks(grace, also=lambda: queue_workers.running_jobs(self.ctx))
        await queue_workers.stop_queue_workers(self.ctx)
        return cut


@pytest.fixture
async def queue() -> AsyncIterator[tuple[str, ArqRedis]]:
    name = f"arq:queue:test-deploy-{uuid4().hex}"
    pool = await create_pool(WorkerSettings.redis_settings)
    yield name, pool
    await pool.delete(name)
    await pool.aclose()


async def test_the_old_server_finishes_its_job_while_the_new_one_takes_the_rest(
    queue: tuple[str, ArqRedis],
) -> None:
    name, pool = queue
    journal = _Journal()
    hold = asyncio.Event()
    old, new = _Server("old", name, journal, hold), _Server("new", name, journal, hold)
    old.start()
    await pool.enqueue_job("job", "long", _queue_name=name)
    await journal.until("old starts long")
    stopping = asyncio.create_task(old.stop(grace=10))
    await quiet()
    new.start()
    for label in ("a", "b", "c"):
        await pool.enqueue_job("job", label, _queue_name=name)
    await journal.until("new ends c")
    assert not stopping.done()

    hold.set()
    assert await stopping == 0
    await new.stop(grace=1)

    # Every job ran once, and nothing new ran on the server that was stopping.
    assert sorted(line for line in journal.lines if "starts" in line) == [
        "new starts a",
        "new starts b",
        "new starts c",
        "old starts long",
    ]
    assert "old ends long" in journal.lines


async def test_a_job_the_old_server_had_no_time_for_runs_again_on_the_new_one(
    queue: tuple[str, ArqRedis],
) -> None:
    name, pool = queue
    journal = _Journal()
    hold = asyncio.Event()
    old, new = _Server("old", name, journal, hold), _Server("new", name, journal, hold)
    old.start()
    await pool.enqueue_job("job", "long", _queue_name=name)
    await journal.until("old starts long")

    assert await old.stop(grace=0.05) == 1
    hold.set()
    new.start()
    await journal.until("new ends long")
    await new.stop(grace=1)

    assert journal.lines == ["old starts long", "new starts long", "new ends long"]
