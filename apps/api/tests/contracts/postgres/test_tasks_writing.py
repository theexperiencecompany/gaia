"""Every way of changing a task: what is refused and in which words, and that open pages hear of the rest."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

from pydantic import TypeAdapter
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
import time_machine

from app.constants.task_work import WaitingOn
from app.constants.tasks import (
    TASK_CHECKLIST_MAX,
    TASK_TRIGGERS_MAX,
    TASKS_CHANGED_EVENT,
    TaskFlag,
    TriggerSetter,
)
from app.db.repositories.tasks import task_repository
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import (
    NextStep,
    TaskExtrasUpdate,
    TaskTriggerDocument,
)
from app.schemas.tasks import (
    ChecklistItemUpdateRequest,
    TaskCreateRequest,
    TaskDetailResponse,
    TaskUpdateRequest,
    TriggerInput,
)
from app.services.tasks import keeping_up, reading, writing
from app.utils.errors import AppError

ME, OTHER = "6812f0b3c9a14e2b7d5a9b01", "6812f0b3c9a14e2b7d5a9b02"
KOLKATA = "Asia/Kolkata"
#: Already the 5th in Kolkata, still the 4th in UTC.
NOW = datetime(2027, 1, 4, 20, 0, tzinfo=UTC)
LATER = {"kind": "at", "run_at": "2027-06-01T00:00:00Z"}
DAILY = {"kind": "schedule", "cron": "0 9 * * *"}
LINK = {"kind": "webhook"}
_TRIGGER: TypeAdapter[TriggerInput] = TypeAdapter(TriggerInput)
_trigger: Callable[[object], TriggerInput] = _TRIGGER.validate_python


@pytest.fixture(autouse=True)
async def told(pg_engine: AsyncEngine, make_user: MakeUser) -> AsyncIterator[AsyncMock]:
    """Every word sent to the user's open pages."""
    for user in (ME, OTHER):
        await make_user(user)
    with patch.object(keeping_up.websocket_manager, "announce", AsyncMock()) as announce:
        yield announce


async def _make(**fields: object) -> TaskDetailResponse:
    request = TaskCreateRequest.model_validate({"title": "Task", **fields})
    return await reading.get_task(ME, (await writing.create_task(ME, request, KOLKATA)).id)


async def _gaias(*triggers: object, **fields: object) -> TaskDetailResponse:
    return await _make(assignee="gaia", triggers=list(triggers), **fields)


async def _edit(task_id: str, **fields: object) -> TaskDetailResponse:
    await writing.update_task(ME, task_id, TaskUpdateRequest.model_validate(fields), KOLKATA)
    return await reading.get_task(ME, task_id)


async def _add(task_id: str, trigger: object) -> TaskTriggerDocument:
    return await writing.add_trigger(ME, task_id, _trigger(trigger), KOLKATA)


async def _line(task_id: str) -> str:
    return (await task_repository.checklist(task_id))[0].id


def _look(at: datetime = NOW + timedelta(days=200)) -> NextStep:
    return NextStep(waiting_on=WaitingOn.EVENT, waiting_for="the bank", check_at=at)


# ---- what is refused ----

Attempt = Callable[[], Awaitable[object]]


async def _own_subtask() -> object:
    task = await _make()
    return await writing.update_extras(ME, task.id, TaskExtrasUpdate(parent_id=task.id))


async def _done_as_subtask() -> object:
    task, parent = await _make(), await _make()
    await _edit(task.id, is_done=True)
    return await writing.update_extras(ME, task.id, TaskExtrasUpdate(parent_id=parent.id))


async def _parent_as_subtask() -> object:
    task, parent = await _make(), await _make()
    await _make(parent_id=task.id)
    return await writing.update_extras(ME, task.id, TaskExtrasUpdate(parent_id=parent.id))


async def _under_a_subtask() -> object:
    child = await _make(parent_id=(await _make()).id)
    return await _make(parent_id=child.id)


async def _under_a_done_one() -> object:
    parent = await _make()
    await _edit(parent.id, is_done=True)
    return await _make(parent_id=parent.id)


async def _waits_on_their_own() -> object:
    return await writing.wait_until(ME, (await _make()).id, _look())


async def _waits_while_off() -> object:
    task = await _gaias()
    await _edit(task.id, is_paused=True)
    return await writing.wait_until(ME, task.id, _look())


async def _too_long_a_list() -> object:
    task = await _make(checklist=["x"] * (TASK_CHECKLIST_MAX - 1))
    await writing.add_checklist_item(ME, task.id, "the last one")
    return await writing.add_checklist_item(ME, task.id, "one too many")


async def _too_many_triggers() -> object:
    task = await _gaias(*([DAILY] * (TASK_TRIGGERS_MAX - 1)))
    await _add(task.id, DAILY)
    return await _add(task.id, DAILY)


async def _edits_a_line_that_is_gone() -> object:
    request = ChecklistItemUpdateRequest(title="x")
    return await writing.edit_checklist_item(ME, (await _make()).id, "gone", request)


async def _removes_a_line_that_is_gone() -> object:
    return await writing.remove_checklist_item(ME, (await _make()).id, "gone")


async def _removes_anothers_trigger() -> object:
    task, other = await _gaias(), await _gaias(DAILY)
    return await writing.remove_trigger(ME, task.id, other.triggers[0].id)


async def _removes_a_trigger_that_is_gone() -> object:
    return await writing.remove_trigger(ME, (await _gaias()).id, "gone")


async def _removes_what_gaia_set() -> object:
    task = await _gaias()
    await writing.wait_until(ME, task.id, _look())
    (check,) = (await reading.get_task(ME, task.id)).triggers
    return await writing.remove_trigger(ME, task.id, check.id)


async def _takes_the_time_off_a_reminder() -> object:
    task = await _make(is_reminder=True, triggers=[DAILY])
    return await writing.remove_trigger(ME, task.id, task.triggers[0].id)


async def _another_kind_of_trigger() -> object:
    task = await _gaias(DAILY)
    trigger = _trigger(LATER)
    return await writing.replace_trigger(ME, task.id, task.triggers[0].id, trigger, KOLKATA)


async def _builds_on_itself_and_a_strangers() -> object:
    task = await _make()
    return await writing.build_on(ME, task.id, [task.id, "gone"])


REFUSED: dict[str, Attempt] = {
    "A task can't be its own subtask": _own_subtask,
    "A finished task can't become a subtask": _done_as_subtask,
    "A task with subtasks can't become one": _parent_as_subtask,
    "A subtask can't have subtasks of its own": _under_a_subtask,
    "A finished task can't get new subtasks": _under_a_done_one,
    "Only a task GAIA does can wait for something": _waits_on_their_own,
    "A task that is done or paused waits for nothing": _waits_while_off,
    f"A checklist can have {TASK_CHECKLIST_MAX} lines at most": _too_long_a_list,
    f"A task can have {TASK_TRIGGERS_MAX} triggers at most": _too_many_triggers,
    "That line isn't on this checklist": _edits_a_line_that_is_gone,
    "That trigger isn't on this task": _removes_anothers_trigger,
    "GAIA set this one to finish its work": _removes_what_gaia_set,
    "A reminder needs a time": _takes_the_time_off_a_reminder,
    "Remove this trigger and add the new kind instead": _another_kind_of_trigger,
    "That time has already passed": lambda: _gaias({"kind": "at", "run_at": NOW}),
    "Add the secret the other service signs with": lambda: _gaias({**LINK, "signing": "stripe"}),
    "Choose how the secret is used, or leave it out": lambda: _gaias(
        {**LINK, "secret": "whsec_12345"}
    ),
    "Only your own task can be a reminder": lambda: _gaias(is_reminder=True),
    "Your own task can repeat; anything else needs GAIA to do it": lambda: _make(triggers=[LATER]),
    "Icons and read-only are for GAIA's tasks": lambda: _make(icon="AlarmClockIcon"),
}


@pytest.mark.parametrize(("why", "attempt"), REFUSED.items(), ids=REFUSED)
async def test_what_a_task_cannot_be_is_refused_in_words_for_the_page(
    why: str, attempt: Attempt
) -> None:
    with time_machine.travel(NOW, tick=False), pytest.raises(AppError) as refused:
        await attempt()
    assert (refused.value.message, refused.value.status_code) == (why, 422)


@pytest.mark.parametrize("attempt", [_removes_a_line_that_is_gone, _removes_a_trigger_that_is_gone])
async def test_taking_off_what_is_not_there_is_refused(attempt: Attempt) -> None:
    with pytest.raises(AppError, match="isn't on this"):
        await attempt()


async def test_a_task_cannot_build_on_itself_or_on_one_that_is_gone() -> None:
    task = await _make()
    with pytest.raises(AppError) as refused:
        await writing.build_on(ME, task.id, [task.id, "gone"])
    assert refused.value.message == f"No other task has the id {task.id}, gone"


@pytest.mark.parametrize("field", ["title", "assignee", "priority", "is_reminder", "delivery"])
async def test_what_a_task_always_has_cannot_be_cleared(field: str) -> None:
    task = await _make()
    with pytest.raises(AppError) as refused:
        await _edit(task.id, **{field: None})
    assert refused.value.message == f"{field} can't be empty"


async def test_a_task_that_is_not_theirs_is_not_there(told: AsyncMock) -> None:
    task = await _gaias(DAILY, checklist=["x"])
    line = await _line(task.id)
    edit = ChecklistItemUpdateRequest(completed=True)
    told.reset_mock()
    for attempt in (
        writing.update_extras(OTHER, task.id, TaskExtrasUpdate(flags=[])),
        writing.wait_until(OTHER, task.id, _look()),
        writing.build_on(OTHER, task.id, []),
        writing.add_checklist_item(OTHER, task.id, "x"),
        writing.edit_checklist_item(OTHER, task.id, line, edit),
        writing.remove_checklist_item(OTHER, task.id, line),
        writing.remove_trigger(OTHER, task.id, task.triggers[0].id),
        writing.replace_all_triggers(OTHER, task.id, [], KOLKATA),
        writing.switch_off_for(OTHER, task.id, DeactivationReason.SUBSCRIPTION_LAPSED),
        writing.delete_task(OTHER, task.id),
        writing.delete_task(ME, "gone"),
        writing.create_task(OTHER, TaskCreateRequest(title="x", parent_id=task.id), KOLKATA),
    ):
        with pytest.raises(AppError) as refused:
            await attempt
        assert refused.value.status_code == 404
        assert refused.value.meta["task_id"] in (task.id, "gone")
    told.assert_not_awaited()


# ---- what a change does ----


async def _changes_extras(task: TaskDetailResponse) -> object:
    return await writing.update_extras(
        ME, task.id, TaskExtrasUpdate(flags=[TaskFlag.ACTION_NEEDED])
    )


async def _changes_a_trigger(task: TaskDetailResponse) -> object:
    trigger = _trigger({"kind": "schedule", "cron": "0 7 * * *"})
    return await writing.replace_trigger(ME, task.id, task.triggers[0].id, trigger, KOLKATA)


async def _ticks_a_line(task: TaskDetailResponse) -> object:
    request = ChecklistItemUpdateRequest(completed=True)
    return await writing.edit_checklist_item(ME, task.id, await _line(task.id), request)


async def _removes_a_line(task: TaskDetailResponse) -> object:
    return await writing.remove_checklist_item(ME, task.id, await _line(task.id))


CHANGES: dict[str, Callable[[TaskDetailResponse], Awaitable[object]]] = {
    "made": lambda _: _make(),
    "renamed": lambda task: _edit(task.id, title="New"),
    "ticked": lambda task: _edit(task.id, is_done=True),
    "flagged": _changes_extras,
    "waiting": lambda task: writing.wait_until(ME, task.id, _look()),
    "line added": lambda task: writing.add_checklist_item(ME, task.id, "y"),
    "line ticked": _ticks_a_line,
    "line removed": _removes_a_line,
    "trigger added": lambda task: _add(task.id, LATER),
    "trigger changed": _changes_a_trigger,
    "trigger removed": lambda task: writing.remove_trigger(ME, task.id, task.triggers[0].id),
    "triggers swapped": lambda task: writing.replace_all_triggers(ME, task.id, [], KOLKATA),
    "switched off": lambda task: writing.switch_off_for(
        ME, task.id, DeactivationReason.SUBSCRIPTION_LAPSED
    ),
    "deleted": lambda task: writing.delete_task(ME, task.id),
}


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
async def test_every_change_shows_on_the_pages_they_have_open(
    told: AsyncMock, change: Callable[[TaskDetailResponse], Awaitable[object]]
) -> None:
    task = await _gaias(DAILY, checklist=["x"])
    told.reset_mock()
    await change(task)
    told.assert_awaited_with(ME, {"type": TASKS_CHANGED_EVENT})


async def test_waiting_says_for_what_and_when_gaia_looks_again() -> None:
    task = await _gaias()
    await writing.wait_until(ME, task.id, _look())
    now = await reading.get_task(ME, task.id)
    stored = await task_repository.get(task.id, user_id=ME)
    assert stored is not None
    assert (stored.waiting_on, now.waiting_for) == (WaitingOn.EVENT, "the bank")
    (check,) = now.triggers
    assert (check.set_by, check.next_fire_at) == (TriggerSetter.GAIA, _look().check_at)


async def test_a_change_of_gaias_leaves_the_rest_as_it_was() -> None:
    parent, last_day = await _make(), NOW + timedelta(days=300)
    task = await _gaias()
    await writing.update_extras(
        ME, task.id, TaskExtrasUpdate(flags=[TaskFlag.ACTION_NEEDED], expires_at=last_day)
    )
    await writing.update_extras(ME, task.id, TaskExtrasUpdate(parent_id=parent.id))
    stored = await task_repository.get(task.id, user_id=ME)
    assert stored is not None
    assert (stored.parent_id, stored.flags, stored.expires_at) == (
        parent.id,
        [TaskFlag.ACTION_NEEDED],
        last_day,
    )


async def test_a_link_cannot_be_guessed_and_its_secret_is_kept_sealed() -> None:
    signed = {**LINK, "signing": "stripe", "secret": "whsec_12345"}
    one, two = await _gaias(signed), await _gaias(signed)
    tokens = set()
    for task in (one, two):
        hook = task.triggers[0].webhook
        assert hook is not None
        assert "whsec_12345" not in hook.model_dump_json()
        tokens.add(hook.path_token)
    assert len(tokens) == 2


# ---- ticking what repeats ----


def _at(day: int, hour: int, minute: int = 0) -> datetime:
    """Return a moment of January 2027 on Kolkata's clock."""
    return datetime(2027, 1, day, hour, minute, tzinfo=UTC) - timedelta(hours=5, minutes=30)


@pytest.mark.parametrize(
    ("crons", "again"),
    [
        (["0 9 * * *"], _at(6, 9)),
        # Ticked before its time today, it is done for today all the same.
        (["0 20 * * *"], _at(6, 20)),
        (["0 0 * * *"], _at(6, 0)),
        (["59 23 * * *"], _at(6, 23, 59)),
        (["0 20 * * *", "0 7 * * 4"], _at(6, 20)),
        (["0 20 * * *", "0 7 * * *"], _at(6, 7)),
    ],
    ids=["morning", "evening", "midnight", "the last minute", "the nearer", "the earlier"],
)
async def test_a_repeating_to_do_ticked_today_comes_back_on_its_next_day(
    crons: list[str], again: datetime
) -> None:
    with time_machine.travel(NOW, tick=False):
        task = await _make(triggers=[{"kind": "schedule", "cron": cron} for cron in crons])
        ticked = await _edit(task.id, is_done=True)
    stored = await task_repository.get(task.id, user_id=ME)
    assert stored is not None
    assert (stored.done_until, stored.last_done_at, ticked.completed_at) == (again, NOW, None)


async def test_a_schedule_on_its_own_clock_comes_back_by_that_clock() -> None:
    with time_machine.travel(NOW, tick=False):
        task = await _make(triggers=[{**DAILY, "timezone": "America/New_York"}])
        await _edit(task.id, is_done=True)
    stored = await task_repository.get(task.id, user_id=ME)
    assert stored is not None
    # Midnight of the 6th in Kolkata is the 5th at 13:30 in New York, past its 9:00 there.
    assert stored.done_until == datetime(2027, 1, 6, 14, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("last", "is_over"),
    [
        ({"max_fires": 1}, True),
        ({"max_fires": 2}, False),
        ({"expires_at": _at(6, 9)}, True),
        ({"expires_at": _at(6, 9, 1)}, False),
        ({"cron": "0 0 * * *", "max_fires": 1}, False),
    ],
    ids=["its only time", "one more", "ends as it would ring", "ends after", "not due yet"],
)
async def test_a_repeating_to_do_ticked_on_its_last_time_is_done(
    last: dict[str, Any], is_over: bool
) -> None:
    with time_machine.travel(NOW, tick=False):
        task = await _make(triggers=[{**DAILY, **last}])
        ticked = await _edit(task.id, is_done=True)
    assert (ticked.completed_at is not None) is is_over
