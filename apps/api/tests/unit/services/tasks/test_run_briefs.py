"""What the agent is told when it takes a run on, by how the run came to it."""

from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.agents.prompts.task_run_prompts import (
    TASK_REARM_BRIEF,
    TASK_STAYS_BRIEF,
    WAKE_REASON_TEXT,
)
from app.constants.task_work import WaitingOn, WakeReason
from app.constants.tasks import (
    RunCause,
    TaskAssignee,
    TriggerKind,
    TriggerSetter,
    TriggerStatus,
)
from app.models.task_models import (
    TaskDocument,
    TaskEventDocument,
    TaskRunDocument,
    TaskTriggerDocument,
)
from app.services.tasks.engine import agent
from app.services.tasks.engine.agent import do_with_agent
from tests.factories import stable_object_id

ME = stable_object_id("me")
TASK = stable_object_id("task")
AT = datetime(2026, 12, 1, 9, tzinfo=UTC)
DAILY = TaskTriggerDocument(
    id="daily",
    user_id=ME,
    task_id=TASK,
    kind=TriggerKind.SCHEDULE,
    set_by=TriggerSetter.USER,
    cron="0 9 * * *",
)


ONCE = TaskTriggerDocument(
    id="once",
    user_id=ME,
    task_id=TASK,
    kind=TriggerKind.AT,
    set_by=TriggerSetter.USER,
    run_at=AT,
    status=TriggerStatus.ENDED,
)


def _task(waiting_on: WaitingOn | None = None) -> TaskDocument:
    return TaskDocument(
        id=TASK,
        user_id=ME,
        title="Log orders",
        assignee=TaskAssignee.GAIA,
        waiting_on=waiting_on,
    )


def _run(cause: RunCause) -> TaskRunDocument:
    return TaskRunDocument(
        id="r1",
        user_id=ME,
        task_id=TASK,
        cause=cause,
        status="running",
        started_at=AT,
        lease_expires_at=AT,
    )


def _event(**payload: object) -> TaskEventDocument:
    return TaskEventDocument(
        id="e1", user_id=ME, task_id=TASK, trigger_id="daily", event_key="k", payload=payload
    )


@pytest.fixture
def world() -> Iterator[SimpleNamespace]:
    """Return the seams: the triggers, the playbook that is trusted, and what a replay leaves."""
    seams = SimpleNamespace(
        told=AsyncMock(return_value=None),
        replay=AsyncMock(),
        triggers=AsyncMock(return_value=[DAILY]),
    )

    async def _brief(task: TaskDocument, run: TaskRunDocument, events: list[object]) -> str:
        return f"do {task.title} in {run.id} for {len(events)}"

    with (
        patch.object(agent, "_triggers", seams.triggers),
        patch.object(agent, "_ready", AsyncMock(return_value=("c1", object()))),
        patch.object(agent, "_named", lambda *_, **__: "named"),
        patch.object(agent, "brief_run", _brief),
        patch.object(agent, "replay", seams.replay),
        patch.object(agent, "_run", seams.told),
    ):
        yield seams


async def test_after_a_replay_that_was_not_believed_it_is_told_what_already_ran(
    world: SimpleNamespace,
) -> None:
    world.replay.return_value = "ALREADY RAN: one mail read"

    await do_with_agent(_task(), _run(RunCause.SCHEDULE), [_event(), _event()])

    [_, _, brief] = world.told.await_args.args
    assert brief.words == "do Log orders in r1 for 2\n\nALREADY RAN: one mail read"


@pytest.mark.parametrize(
    ("trigger", "waiting_on", "ends", "repeats"),
    [
        (DAILY, None, TASK_STAYS_BRIEF, True),
        (
            ONCE,
            WaitingOn.SUBTASKS,
            TASK_REARM_BRIEF.format(why=WAKE_REASON_TEXT[WakeReason.SUBTASK_CHECK]),
            False,
        ),
    ],
    ids=["it repeats", "it is done once"],
)
async def test_an_answer_goes_to_the_run_that_asked_with_how_that_run_ends(
    world: SimpleNamespace,
    trigger: TaskTriggerDocument,
    waiting_on: WaitingOn | None,
    ends: str,
    repeats: bool,
) -> None:
    world.triggers.return_value = [trigger]
    answer = _event(note="The user approved it.", conversation_id="c9", approved="Sent it")

    await do_with_agent(_task(waiting_on), _run(RunCause.RESUME), [answer])

    [_, _, brief] = world.told.await_args.args
    assert brief.words == f"The user approved it.\n\n{ends}"
    assert (brief.chat_id, brief.goes_on, brief.is_repeating) == ("c9", True, repeats)
