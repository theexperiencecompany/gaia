"""The broadcast cron: once a minute, reporting how many people it settled."""

from unittest.mock import AsyncMock, patch

from app.workers.tasks.broadcast_tasks import broadcasts_cron


async def test_it_runs_once_a_minute_and_reports_who_it_settled() -> None:
    job = broadcasts_cron()
    with patch(
        "app.workers.tasks.broadcast_tasks.run_broadcasts", new=AsyncMock(return_value=7)
    ) as run:
        report = await job.coroutine({})

    assert (job.minute, job.second) == (None, 30)
    run.assert_awaited_once_with()
    assert report == "broadcasts: 7 people settled"
