"""The job a run's model calls are booked under, read off what the run works on."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.briefing import DAILY_BRIEFING_TASK_KEY, WEEKLY_DIGEST_TASK_KEY
from app.constants.llm_ledger import LlmJob
from app.constants.tasks import TaskAssignee
from app.helpers.agent_helpers import (
    AgentIdentity,
    AgentLane,
    AgentThread,
    AgentTurn,
    build_agent_config,
)
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.models.external_ref_models import ExternalRefSource
from app.models.task_models import TaskDocument
from app.services import llm_jobs
from app.services.llm_jobs import job_of_run

USER = "6a40d2f0c1b2a3d4e5f60718"


def _stored(source: ExternalRefSource | None = None, system_key: str | None = None) -> TaskDocument:
    return TaskDocument(
        id="task-1",
        user_id=USER,
        assignee=TaskAssignee.GAIA,
        title="T",
        system_key=system_key,
        external_ref_source=source,
        external_ref_id="t1" if source else None,
    )


@pytest.fixture
def task() -> Iterator[AsyncMock]:
    with patch.object(llm_jobs.task_repository, "get", AsyncMock()) as read:
        yield read


@pytest.mark.parametrize(
    ("stored", "job"),
    [
        (_stored(system_key="calendar:meeting_prep"), LlmJob.MEETING_PREP),
        (_stored(system_key="calendar:meeting_reminder"), LlmJob.MEETING_PREP),
        (_stored(system_key=DAILY_BRIEFING_TASK_KEY), LlmJob.BRIEF),
        (_stored(system_key=WEEKLY_DIGEST_TASK_KEY), LlmJob.BRIEF),
        (_stored(system_key="gmail:email_intelligence"), LlmJob.TASK),
        (_stored(ExternalRefSource.GMAIL_THREAD), LlmJob.EMAIL_THREAD),
        (_stored(ExternalRefSource.INBOX_DESK), LlmJob.INBOX_DESK),
        (_stored(ExternalRefSource.APP_LEARNER), LlmJob.TASK),
        (_stored(), LlmJob.TASK),
        (None, LlmJob.TASK),
    ],
    ids=[
        "meeting-prep",
        "meeting-reminder",
        "daily-brief",
        "weekly-digest",
        "another-built-in",
        "email-thread",
        "inbox-desk",
        "app-learner",
        "the-users-own",
        "deleted",
    ],
)
async def test_a_tasks_run_is_named_by_which_task_it_is(
    task: AsyncMock, stored: TaskDocument | None, job: LlmJob
) -> None:
    task.return_value = stored

    assert await job_of_run(USER, task_id="task-1") is job
    task.assert_awaited_once_with("task-1", user_id=USER)


async def test_a_run_on_no_task_is_a_chat() -> None:
    assert await job_of_run(USER, task_id=None) is LlmJob.CHAT


# --- where a run gets it -------------------------------------------------------- #


async def _configurable(
    turn: AgentTurn, parent: AgentConfigurable | None = None
) -> AgentConfigurable:
    config = await build_agent_config(
        identity=AgentIdentity(
            conversation_id="8f2a1c4e-0b3d-4a71-9c62-5d8e1f0a7b34",
            user={"user_id": USER, "email": None, "name": "T", "timezone": "UTC"},
            agent_name="executor_agent",
        ),
        lane=AgentLane(),
        thread=AgentThread(base_configurable=parent),
        turn=turn,
    )
    return agent_configurable(config)


async def test_a_tasks_run_names_its_job_and_every_child_inherits_it(task: AsyncMock) -> None:
    task.return_value = _stored(ExternalRefSource.GMAIL_THREAD)

    root = await _configurable(AgentTurn(active_task_id="task-1"))
    child = await _configurable(AgentTurn(), parent=root)

    assert root.get("job") is child.get("job") is LlmJob.EMAIL_THREAD
    task.assert_awaited_once()


async def test_a_user_writing_in_a_tasks_chat_is_chatting(task: AsyncMock) -> None:
    turn = AgentTurn(active_task_id="task-1", job=LlmJob.CHAT)

    assert (await _configurable(turn)).get("job") is LlmJob.CHAT
    task.assert_not_awaited()


async def test_a_child_of_a_run_stored_before_jobs_looks_nothing_up(task: AsyncMock) -> None:
    old: AgentConfigurable = {"user_id": USER, "active_task_id": "task-1"}

    assert (await _configurable(AgentTurn(), parent=old)).get("job") is None
    task.assert_not_awaited()
