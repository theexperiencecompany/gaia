"""The job every connect queues to bring back what the app's death stopped."""

from unittest.mock import AsyncMock

import pytest

from app.workers.tasks import paused_work_tasks
from app.workers.tasks.paused_work_tasks import resume_paused_work_task
from tests.factories import make_user_id
from tests.helpers import captured_wide_event

USER_ID = make_user_id()


async def test_the_job_brings_back_the_apps_tasks_and_says_how_many(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connected = AsyncMock(return_value=3)
    monkeypatch.setattr(paused_work_tasks, "app_connected", connected)

    async with captured_wide_event() as event:
        summary = await resume_paused_work_task({}, USER_ID, "gmail", "acct-1", False)

    connected.assert_awaited_once_with(USER_ID, "gmail", "acct-1", is_primary_live=False)
    assert summary == "resume_paused_work gmail: 3 tasks"
    assert (event["user_id"], event["integration_id"]) == (USER_ID, "gmail")
