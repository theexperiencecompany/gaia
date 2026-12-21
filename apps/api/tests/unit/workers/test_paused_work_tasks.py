"""The job every connect queues to resume what the integration's dead sign-in paused."""

from unittest.mock import AsyncMock

import pytest

from app.services.workflow.integration_pause import ResumedWork
from app.workers.tasks import paused_work_tasks
from app.workers.tasks.paused_work_tasks import resume_paused_work_task
from tests.factories import make_user_id
from tests.helpers import captured_wide_event

USER_ID = make_user_id()


async def test_the_job_resumes_the_connects_paused_work_and_records_what_came_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resume = AsyncMock(return_value=ResumedWork(workflows=1, todos=2))
    monkeypatch.setattr(paused_work_tasks, "resume_paused_work", resume)

    async with captured_wide_event() as event:
        summary = await resume_paused_work_task({}, USER_ID, "gmail", "acct-1", False)

    resume.assert_awaited_once_with(USER_ID, "gmail", "acct-1", False)
    assert summary == "resume_paused_work gmail: 1 workflows, 2 todos"
    assert (event["user_id"], event["integration_id"]) == (USER_ID, "gmail")
    assert event["paused_work"] == {"workflows": 1, "todos": 2}
