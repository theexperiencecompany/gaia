"""What a reminder sends: its words when it rings, one line if it is ignored, and what the chat since then means."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, ME, MINUTE, World
from tests.helpers import captured_wide_event, last_await
import time_machine

from app.agents.prompts.task_prompts import IGNORED_REMINDER_PROMPT
from app.constants.notifications import NotificationKind, ProactiveMessageClass
from app.constants.tasks import REMINDER_REPLIES_READ
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.tasks import task_repository
from app.models.agent_models import get_user_id
from app.models.notification.details_models import TaskNotification
from app.models.notification.notification_models import (
    ChannelConfig,
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
    notification_id,
)
from app.models.outbox_models import TaskReminder
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import TaskDocument, TaskUpdate
from app.services.delivery.chat_channel import InApp
from app.services.scheduler_metrics import SCHEDULED_TASK_TOTAL
from app.services.tasks.engine import telling
from app.services.tasks.engine.telling import IgnoredReminder, remind
from shared.py.analytics import UserId
from shared.py.analytics.catalog.tasks import TaskReminderRang
from shared.py.ids import new_object_id

SOMEONE_ELSE = "6812f0b3c9a14e2b7d5a9b02"
KOLKATA = "Asia/Kolkata"
#: Nine in the morning in Kolkata.
NINE = datetime(2027, 1, 4, 3, 30, tzinfo=UTC)
LATER = datetime(2027, 1, 4, 6, 42, 11, tzinfo=UTC)
CHAT = "8f2a1c4e-0b3d-4a71-9c62-5d8e1f0a7b34"


@pytest.fixture(autouse=True)
def now() -> Iterator[None]:
    """Stand a little past three hours after the ring."""
    with time_machine.travel(LATER, tick=False):
        yield


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    here = World(pg_engine, NINE - DAY)
    await here.move_to(KOLKATA)
    return here


@dataclass
class Seams:
    notify: AsyncMock
    paid: AsyncMock
    capture: MagicMock
    blocked: MagicMock
    model: AsyncMock


@pytest.fixture(autouse=True)
def seams() -> Iterator[Seams]:
    made = Seams(AsyncMock(), AsyncMock(), MagicMock(), MagicMock(), AsyncMock())
    made.notify.return_value.target = InApp()
    made.paid.side_effect = lambda user_id: user_id == ME
    with (
        patch.object(telling.notification_service, "notify", made.notify),
        patch.object(telling, "is_paid", made.paid),
        patch.object(telling, "capture", made.capture),
        patch.object(telling, "capture_paywall_block", made.blocked),
        patch.object(telling, "ainvoke_structured", made.model),
        patch.object(telling, "untrusted_fence", lambda: "FENCE"),
    ):
        yield made


async def _rang(world: World, **fields: object) -> TaskDocument:
    """Return a reminder that rang at nine and is still open."""
    asked = {
        "title": "Call mum",
        "assignee": "user",
        "is_reminder": True,
        "due": {"on": "2027-01-04", "time": "09:00"},
    }
    task = await world.make(**{**asked, **fields})
    rang = TaskUpdate(reminded_at=NINE, reminder_count=1)
    await task_repository.update(task, user_id=ME, update=rang)
    return await _read(task)


async def _read(task_id: str) -> TaskDocument:
    task = await task_repository.get(task_id, user_id=ME)
    assert task is not None
    return task


def _owes(task: TaskDocument, *, is_follow_up: bool = False, of: str = ME) -> TaskReminder:
    return TaskReminder(user_id=of, task_id=task.id, rang_at=NINE, is_follow_up=is_follow_up)


def _read_as(seams: Seams, verdict: str, **read: object) -> None:
    said = {"verdict": verdict, "later_at": None, "message": None, **read}
    seams.model.return_value = IgnoredReminder.model_validate(said)


def _counted() -> dict[str, float]:
    return {
        outcome: SCHEDULED_TASK_TOTAL.labels("reminder", outcome)._value.get()
        for outcome in ("ok", "failed")
    }


async def test_it_rings_in_the_users_words_where_they_asked_for_it(
    world: World, seams: Seams
) -> None:
    task = await _rang(world, body="About Sunday", delivery_channel="telegram")
    before = _counted()

    await remind(_owes(task))

    assert last_await(seams.notify).args == (
        NotificationRequest(
            id=notification_id(ME, "task_reminder", f"{task.id}:{NINE.isoformat()}:ring"),
            user_id=ME,
            source=NotificationSourceEnum.AI_REMINDER,
            priority=1,
            content=NotificationContent(title="Call mum", body="About Sunday"),
            details=TaskNotification(kind=NotificationKind.REMINDER, task_id=task.id),
            message="Call mum\nAbout Sunday",
            message_class=ProactiveMessageClass.USER_TIMED,
            channels=[
                ChannelConfig(channel_type="inapp"),
                ChannelConfig(channel_type="telegram"),
            ],
            created_at=LATER,
        ),
    )
    seams.capture.assert_called_once_with(
        UserId(ME),
        TaskReminderRang(task_id=task.id, destination="in_app", destination_basis="no_chat_app"),
    )
    assert _counted() == {**before, "ok": before["ok"] + 1}


async def test_it_goes_to_the_chat_it_was_set_in(world: World, seams: Seams) -> None:
    task = await _rang(world)
    from_chat = task.model_copy(update={"source_conversation_id": CHAT})

    with patch.object(task_repository, "get", AsyncMock(return_value=from_chat)):
        await remind(_owes(task))

    assert last_await(seams.notify).args[0].conversation_id == CHAT


@pytest.mark.parametrize(("zone", "said"), [(KOLKATA, "9:00 AM"), (None, "3:30 AM")])
async def test_one_with_no_words_but_its_title_shows_when_it_rang_on_the_users_clock(
    world: World, seams: Seams, zone: str | None, said: str
) -> None:
    task = await _rang(world)
    async with world.db.begin() as connection:
        await connection.execute(text("UPDATE users SET timezone = :zone"), {"zone": zone})

    await remind(_owes(task))

    request = last_await(seams.notify).args[0]
    assert (request.message, request.content.body) == ("Call mum", f"Reminder for {said}")


@pytest.mark.parametrize("change", ["done", "switched off", "moved", "someone else's"])
async def test_one_that_no_longer_stands_says_nothing_and_counts_as_nothing(
    world: World, seams: Seams, change: str
) -> None:
    task = await _rang(world)
    match change:
        case "done":
            await world.change(task.id, is_done=True)
        case "switched off":
            await world.change(task.id, is_paused=True)
        case "moved":
            await world.change(task.id, due={"on": "2027-01-05", "time": "09:00"})
    before = _counted()

    await remind(_owes(task, of=SOMEONE_ELSE if change == "someone else's" else ME))

    seams.notify.assert_not_awaited()
    seams.blocked.assert_not_called()
    assert _counted() == before


async def test_a_lapsed_plan_switches_it_off_says_why_and_counts_the_wall(
    world: World, seams: Seams
) -> None:
    task = await _rang(world)
    seams.paid.side_effect = lambda user_id: user_id != ME
    before = _counted()

    await remind(_owes(task))

    off = await _read(task.id)
    assert (off.paused_at, off.pause_reason) == (LATER, DeactivationReason.SUBSCRIPTION_LAPSED)
    seams.blocked.assert_called_once_with(ME, "reminder")
    seams.notify.assert_not_awaited()
    assert _counted() == before


async def test_a_message_that_could_not_go_out_is_counted_and_tried_again(
    world: World, seams: Seams
) -> None:
    task = await _rang(world)
    seams.notify.side_effect = ConnectionError("telegram down")
    before = _counted()

    with pytest.raises(ConnectionError, match="telegram down"):
        await remind(_owes(task))

    assert _counted() == {**before, "failed": before["failed"] + 1}


# ---- ignored ----


async def test_the_chat_since_it_rang_is_read_on_the_users_clock_and_the_user_pays(
    world: World, seams: Seams
) -> None:
    task = await _rang(world, body="About Sunday")
    _read_as(seams, "done")
    said = AsyncMock(return_value=["On it", "Later maybe"])

    with patch.object(conversation_repository, "said_since", said):
        await remind(_owes(task, is_follow_up=True))

    said.assert_awaited_once_with(ME, NINE, limit=REMINDER_REPLIES_READ)
    assert last_await(seams.model).args == (
        IgnoredReminder,
        IGNORED_REMINDER_PROMPT.format(
            fence="FENCE",
            title="Call mum",
            details="About Sunday",
            rang_at="Mon 04 Jan, 09:00",
            now="2027-01-04T12:12+05:30",
            said="- On it\n- Later maybe",
        ),
    )
    how = last_await(seams.model).kwargs
    assert (how["label"], how["options"].schema_held) == ("task_reminder_follow_up", True)
    assert get_user_id(how["config"]) == ME


async def test_with_nothing_said_and_no_details_the_model_reads_just_that(
    world: World, seams: Seams
) -> None:
    task = await _rang(world)
    async with world.db.begin() as connection:
        await connection.execute(text("UPDATE users SET timezone = NULL"))
    _read_as(seams, "done")

    await remind(_owes(task, is_follow_up=True))

    assert last_await(seams.model).args[1] == IGNORED_REMINDER_PROMPT.format(
        fence="FENCE",
        title="Call mum",
        details="(none)",
        rang_at="Mon 04 Jan, 03:30",
        now="2027-01-04T06:42+00:00",
        said="(nothing)",
    )


async def test_an_ignored_one_is_asked_about_once_in_one_plain_line(
    world: World, seams: Seams
) -> None:
    task = await _rang(world, body="About Sunday")
    _read_as(seams, "still_open", message="  Did you get hold of mum? ")
    before = _counted()

    async with captured_wide_event() as event:
        await remind(_owes(task, is_follow_up=True))

    request = last_await(seams.notify).args[0]
    ring = f"{task.id}:{NINE.isoformat()}:follow_up"
    assert request.id == notification_id(ME, "task_reminder", ring)
    assert (request.message, request.content.body) == ("Did you get hold of mum?",) * 2
    assert request.message_class is ProactiveMessageClass.ROUTINE
    assert event["reminder_follow_up"] == {"task_id": task.id, "verdict": "still_open"}
    seams.capture.assert_not_called()
    assert _counted() == {**before, "ok": before["ok"] + 1}


async def test_one_they_said_they_did_is_ticked_off_and_not_asked_about(
    world: World, seams: Seams
) -> None:
    task = await _rang(world)
    _read_as(seams, "done")

    await remind(_owes(task, is_follow_up=True))

    assert (await _read(task.id)).completed_at is not None
    seams.notify.assert_not_awaited()


async def test_a_repeating_one_they_did_is_done_until_its_next_time_on_their_clock(
    world: World, seams: Seams
) -> None:
    task = await _rang(world, due=None, triggers=[{"kind": "schedule", "cron": "0 9 * * *"}])
    _read_as(seams, "done")

    await remind(_owes(task, is_follow_up=True))

    done = await _read(task.id)
    assert (done.completed_at, done.done_until) == (None, NINE + DAY)


async def test_one_they_put_off_rings_at_that_time_on_its_own_clock(
    world: World, seams: Seams
) -> None:
    task = await _rang(world)
    await world.move_to("Europe/Paris")
    _read_as(seams, "later", later_at=LATER + DAY)

    await remind(_owes(task, is_follow_up=True))

    moved = await _read(task.id)
    assert (moved.due_at, moved.due_timezone) == (LATER.replace(second=0) + DAY, KOLKATA)
    seams.notify.assert_not_awaited()


async def test_a_repeating_one_put_off_just_comes_round_again(world: World, seams: Seams) -> None:
    task = await _rang(world, due=None, triggers=[{"kind": "schedule", "cron": "0 9 * * *"}])
    _read_as(seams, "later", later_at=None)

    await remind(_owes(task, is_follow_up=True))

    assert (await _read(task.id)).due_on is None


@pytest.mark.parametrize(
    ("verdict", "read"),
    [
        ("still_open", {}),
        ("still_open", {"message": "  "}),
        ("later", {}),
        ("later", {"later_at": LATER}),
        ("later", {"later_at": LATER - MINUTE}),
    ],
)
async def test_a_reading_that_makes_no_sense_fails_by_the_reminders_id_and_sends_nothing(
    world: World, seams: Seams, verdict: str, read: dict[str, object]
) -> None:
    task = await _rang(world)
    _read_as(seams, verdict, **read)
    why = {
        "still_open": f"the follow-up to reminder {task.id} came back with no message",
        "later": f"reminder {task.id} was to move, but not to a time still ahead",
    }

    with pytest.raises(ValueError, match=f"^{why[verdict]}$"):
        await remind(_owes(task, is_follow_up=True))

    seams.notify.assert_not_awaited()


async def test_a_reminder_deleted_since_it_rang_says_nothing(world: World, seams: Seams) -> None:
    task = await _rang(world)

    await remind(_owes(task.model_copy(update={"id": new_object_id()})))

    seams.notify.assert_not_awaited()
