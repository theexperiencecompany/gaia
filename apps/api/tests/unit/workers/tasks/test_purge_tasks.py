"""The retention cron reports what it deleted, per table, in the job result and the wide event."""

from datetime import UTC
from unittest.mock import AsyncMock, patch

from app.workers.tasks.purge_tasks import purge_expired_rows
from tests.helpers import captured_wide_event, last_await


async def test_the_job_result_and_wide_event_carry_the_count_per_table() -> None:
    purged = {"llm_calls": 4, "notifications": 0}
    purge = AsyncMock(return_value=purged)
    with patch("app.workers.tasks.purge_tasks.purge_expired", purge):
        async with captured_wide_event() as event:
            result = await purge_expired_rows({})

    assert last_await(purge).args[0].tzinfo is UTC
    assert result == "llm_calls=4 notifications=0"
    assert event["purge_expired"] == purged


async def test_a_run_that_purged_nothing_returns_an_empty_report() -> None:
    with patch("app.workers.tasks.purge_tasks.purge_expired", AsyncMock(return_value={})):
        assert await purge_expired_rows({}) == ""
