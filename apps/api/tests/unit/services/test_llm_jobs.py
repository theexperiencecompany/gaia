"""The job a run's model calls are booked under, read off what the run works on."""

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.briefing import DAILY_BRIEFING_WORKFLOW_KEY
from app.constants.llm_ledger import LlmJob
from app.helpers.agent_helpers import (
    AgentIdentity,
    AgentLane,
    AgentThread,
    AgentTurn,
    build_agent_config,
)
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.models.todo_models import ExternalRef, ExternalRefSource
from app.services import llm_jobs
from app.services.llm_jobs import job_of_run

USER = "6a40d2f0c1b2a3d4e5f60718"


@pytest.fixture
def workflow() -> Iterator[AsyncMock]:
    with patch.object(llm_jobs.workflow_repository, "get_for_user", AsyncMock()) as read:
        yield read


@pytest.fixture
def todo() -> Iterator[AsyncMock]:
    with patch.object(llm_jobs.todo_repository, "get", AsyncMock()) as read:
        yield read


@pytest.mark.parametrize(
    ("key", "job"),
    [
        (None, LlmJob.WORKFLOW),
        ("gmail:email_intelligence", LlmJob.WORKFLOW),
        ("calendar:meeting_prep", LlmJob.MEETING_PREP),
        ("calendar:meeting_reminder", LlmJob.MEETING_PREP),
        (DAILY_BRIEFING_WORKFLOW_KEY, LlmJob.BRIEF),
    ],
)
async def test_a_workflow_run_is_named_by_which_workflow_it_is(
    workflow: AsyncMock, key: str | None, job: LlmJob
) -> None:
    workflow.return_value = SimpleNamespace(system_workflow_key=key)

    # A workflow working on a todo is still the workflow's spend.
    assert await job_of_run(USER, workflow_id="wf-1", todo_id="todo-1") is job
    workflow.assert_awaited_once_with("wf-1", USER)


@pytest.mark.parametrize(
    ("source", "job"),
    [
        (ExternalRefSource.GMAIL_THREAD, LlmJob.EMAIL_THREAD),
        (ExternalRefSource.INBOX_DESK, LlmJob.INBOX_DESK),
        (ExternalRefSource.APP_LEARNER, LlmJob.TODO),
        (None, LlmJob.TODO),
    ],
)
async def test_a_todo_run_is_named_by_what_the_todo_follows(
    todo: AsyncMock, source: ExternalRefSource | None, job: LlmJob
) -> None:
    ref = ExternalRef(source=source, id="t1") if source else None
    todo.return_value = SimpleNamespace(external_ref=ref)

    assert await job_of_run(USER, workflow_id=None, todo_id="todo-1") is job
    todo.assert_awaited_once_with("todo-1", user_id=USER)


async def test_a_deleted_todo_is_still_todo_work(todo: AsyncMock) -> None:
    todo.return_value = None

    assert await job_of_run(USER, workflow_id=None, todo_id="gone") is LlmJob.TODO


async def test_a_run_on_neither_is_a_chat() -> None:
    assert await job_of_run(USER, workflow_id=None, todo_id=None) is LlmJob.CHAT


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


async def test_a_todos_run_names_its_job_and_every_child_inherits_it(todo: AsyncMock) -> None:
    todo.return_value = SimpleNamespace(
        external_ref=ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t1")
    )

    root = await _configurable(AgentTurn(active_todo_id="todo-1"))
    child = await _configurable(AgentTurn(), parent=root)

    assert root.get("job") is child.get("job") is LlmJob.EMAIL_THREAD
    todo.assert_awaited_once()


async def test_a_workflows_run_names_the_workflows_job(workflow: AsyncMock) -> None:
    workflow.return_value = SimpleNamespace(system_workflow_key="calendar:meeting_prep")

    root = await _configurable(AgentTurn(workflow_id="wf-1", active_todo_id="todo-1"))

    assert root.get("job") is LlmJob.MEETING_PREP
    workflow.assert_awaited_once_with("wf-1", USER)


async def test_a_user_writing_in_a_todos_chat_is_chatting(todo: AsyncMock) -> None:
    turn = AgentTurn(active_todo_id="todo-1", job=LlmJob.CHAT)

    assert (await _configurable(turn)).get("job") is LlmJob.CHAT
    todo.assert_not_awaited()


async def test_a_child_of_a_run_stored_before_jobs_looks_nothing_up(todo: AsyncMock) -> None:
    old: AgentConfigurable = {"user_id": USER, "active_todo_id": "todo-1"}

    assert (await _configurable(AgentTurn(), parent=old)).get("job") is None
    todo.assert_not_awaited()
