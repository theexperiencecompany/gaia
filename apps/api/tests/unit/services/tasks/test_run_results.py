"""How a finished run is closed: what the user was told, as they can read it again later."""

from unittest.mock import AsyncMock, patch

import pytest

from app.agents.core.background.todo_run import FinishedTodoRun
from app.constants.tasks import TASK_RUN_SUMMARY_MAX_CHARS, TaskDelivery
from app.models.task_models import TaskDocument
from app.models.workflow_models import TriggerType
from app.services.tasks.engine import agent, delivering
from shared.py.conversation_wire import NEW_MESSAGE_BREAKER, ReplyOutcome

pytestmark = pytest.mark.unit

TASK = TaskDocument(id="t1", user_id="u1", title="Compare venues", assignee="gaia")
SAID = f"Riverside is cheapest.{NEW_MESSAGE_BREAKER}See gaia-link:abc"
READ = "Riverside is cheapest.\n\nSee https://heygaia.link/abc"


def _finished(**fields: object) -> FinishedTodoRun:
    said = {
        "run_id": "r1",
        "todo_id": "t1",
        "user_id": "u1",
        "conversation_id": "c1",
        "trigger_type": TriggerType.SCHEDULE,
        "result_text": f"  {'x' * (TASK_RUN_SUMMARY_MAX_CHARS + 5)}  ",
        "write_up": SAID,
        "reply": ReplyOutcome.ANSWERED,
    }
    return FinishedTodoRun.model_validate({**said, **fields})


@pytest.mark.parametrize(
    ("delivery", "told"),
    [
        (TaskDelivery.NOW, READ),
        (TaskDelivery.BRIEF, READ),
        (TaskDelivery.SILENT, READ),
        (None, None),
    ],
)
async def test_a_result_is_kept_as_the_user_reads_it_when_there_was_one(
    delivery: TaskDelivery | None, told: str | None
) -> None:
    as_it_stands = TASK.model_copy(update={"title": "Compare five venues"})
    links = AsyncMock(
        side_effect=lambda _user, text: text.replace("gaia-link:abc", "https://heygaia.link/abc")
    )
    with (
        patch.object(agent.task_repository, "get", AsyncMock(return_value=as_it_stands)) as get,
        patch.object(agent, "deliver", AsyncMock(return_value=delivery)) as deliver,
        patch.object(delivering, "resolve_link_placeholders", links),
    ):
        finished = _finished()
        result = await agent._done(TASK, finished, [], is_repeating=True)

    assert (result.status, result.delivery, result.told) == ("success", delivery, told)
    assert (result.is_waiting, result.conversation_id, result.trace) == (False, "c1", [])
    assert result.summary == "x" * TASK_RUN_SUMMARY_MAX_CHARS + "…"
    get.assert_awaited_once_with("t1", user_id="u1")
    deliver.assert_awaited_once_with(as_it_stands, finished, is_repeating=True)
    assert [call.args for call in links.await_args_list] == ([("u1", SAID)] if told else [])


async def test_a_task_deleted_during_its_run_tells_nobody() -> None:
    with (
        patch.object(agent.task_repository, "get", AsyncMock(return_value=None)),
        patch.object(agent, "deliver", AsyncMock()) as deliver,
    ):
        result = await agent._done(TASK, _finished(result_text=" "), [], is_repeating=False)
    assert (result.delivery, result.told, result.summary) == (None, None, None)
    deliver.assert_not_awaited()
