"""The outbox drain cron: its schedule, and the outcome counts the task reports."""

from collections import Counter
from unittest.mock import AsyncMock, patch

from app.constants.outbox import OUTBOX_DRAIN_SECONDS, OutboxOutcome
from app.workers.tasks.outbox_tasks import drain_outbox_task, outbox_drain_cron


def test_the_drain_fires_on_the_configured_seconds_of_every_minute() -> None:
    job = outbox_drain_cron()

    assert job.second == set(OUTBOX_DRAIN_SECONDS)


async def test_the_task_reports_every_outcome_including_the_ones_that_did_not_happen() -> None:
    attempts = Counter({OutboxOutcome.DONE: 3, OutboxOutcome.FAILED: 1})
    with patch("app.workers.tasks.outbox_tasks.drain_outbox", new=AsyncMock(return_value=attempts)):
        report = await drain_outbox_task({})

    assert report == "done=3 retried=0 failed=1"


async def test_the_cron_runs_the_drain_behind_the_worker_envelope() -> None:
    drain = AsyncMock(return_value=Counter({OutboxOutcome.RETRIED: 2}))
    with patch("app.workers.tasks.outbox_tasks.drain_outbox", new=drain):
        report = await outbox_drain_cron().coroutine({})

    drain.assert_awaited_once_with()
    assert report == "done=0 retried=2 failed=0"
