"""What a finished run's result does: sent now, held for the brief, kept in the task, or nothing at all."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import ME, MINUTE, OK, World
from tests.helpers import last_await
from tests.unit.services.conversation.log_helpers import todo_run

from app.agents.core.background.todo_run import FinishedTodoRun
from app.agents.prompts.comms_prompts import task_delivery_note
from app.constants.briefing import BriefItemSource
from app.constants.chat import ConversationSource
from app.constants.notifications import (
    NotificationChannel,
    NotificationKind,
    ProactiveMessageClass,
)
from app.constants.task_work import (
    CANVAS_KEY_DETAILS_SECTION,
    CANVAS_STANDING_RULES_SECTION,
    DELIVERY_KEY_DETAILS_MAX_CHARS,
    STANDING_RULES_MAX_CHARS,
)
from app.constants.tasks import TASK_RUN_HISTORY, RunCause, TaskDelivery, TaskDocumentKind
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.tasks import task_repository
from app.models.conversation_log_models import Notice
from app.models.notification.details_models import TaskNotification
from app.models.notification.notification_models import (
    ChannelConfig,
    ChannelDeliveryStatus,
    NotificationContent,
    NotificationRecord,
    NotificationRequest,
    NotificationSourceEnum,
    NotificationStatus,
    notification_id,
)
from app.models.task_models import TaskDocument, TaskRunDocument
from app.models.workflow_execution_models import RunEndReason
from app.models.workflow_models import TriggerType
from app.services.briefing.held import held_items
from app.services.delivery.chat_channel import ChatChannel
from app.services.notification.orchestrator import Notified
from app.services.tasks import talking
from app.services.tasks.engine import delivering
from app.services.tasks.engine.delivering import deliver, write_up_note
from shared.py.analytics import UserId
from shared.py.analytics.catalog.tasks import TaskResultDelivered
from shared.py.conversation_wire import ReplyOutcome

NOW = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)
SAID = "Fares dropped.\n\nThe link: LINK<NEW_MESSAGE_BREAK>Book it?"


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, NOW)


@dataclass
class Seams:
    notify: AsyncMock
    capture: MagicMock
    briefs: AsyncMock
    accept: AsyncMock


@pytest.fixture(autouse=True)
def seams() -> Iterator[Seams]:
    """Stand in for sending: Telegram takes the message; the user has a brief to come today."""
    record = NotificationRecord.model_construct(
        status=NotificationStatus.DELIVERED,
        channels=[
            ChannelDeliveryStatus(channel_type="telegram", status=NotificationStatus.DELIVERED)
        ],
    )
    target = ChatChannel(source=ConversationSource.TELEGRAM, platform_user_id="tg-1")
    made = Seams(
        AsyncMock(return_value=Notified(record=record, target=target)),
        MagicMock(),
        AsyncMock(),
        AsyncMock(),
    )
    made.briefs.side_effect = lambda user_id: user_id == ME

    async def with_links(user_id: str, said: str) -> str:
        return said.replace("LINK", f"https://gaia.test/{user_id}")

    with (
        patch.object(delivering.notification_service, "notify", made.notify),
        patch.object(delivering, "capture", made.capture),
        patch.object(delivering, "brief_carries_today", made.briefs),
        patch.object(delivering, "resolve_link_placeholders", with_links),
        patch.object(delivering, "accept", made.accept),
        patch.object(delivering, "runtime_ports"),
    ):
        yield made


async def _task(world: World, **fields: object) -> TaskDocument:
    task_id = await world.make(title="Watch fares", **fields)
    found = await task_repository.get(task_id, user_id=ME)
    assert found is not None
    return found


async def _finished(task: TaskDocument, **said: object) -> FinishedTodoRun:
    given = {
        "run_id": "run-1",
        "todo_id": task.id,
        "user_id": ME,
        "conversation_id": await talking.open_chat(ME, task.id),
        "trigger_type": TriggerType.SCHEDULE,
        "result_text": "Checked the fares",
        "write_up": SAID,
        "reply": ReplyOutcome.ANSWERED,
    }
    return FinishedTodoRun.model_validate({**given, **said})


async def test_a_result_is_sent_where_the_task_says_and_counted(world: World, seams: Seams) -> None:
    task = await _task(world, delivery="now", delivery_channel="telegram")
    finished = await _finished(task, message_class=ProactiveMessageClass.URGENT)

    assert await deliver(task, finished, is_repeating=True) is TaskDelivery.NOW

    link = f"https://gaia.test/{ME}"
    (request,) = last_await(seams.notify).args
    assert request == NotificationRequest(
        id=notification_id(ME, "task_run", "run-1"),
        user_id=ME,
        source=NotificationSourceEnum.BACKGROUND_JOB,
        content=NotificationContent(
            title="Watch fares", body=f"Fares dropped.\n\nThe link: {link}\n\nBook it?"
        ),
        details=TaskNotification(kind=NotificationKind.TASK, task_id=task.id),
        message=f"Fares dropped.\n\nThe link: {link}<NEW_MESSAGE_BREAK>Book it?",
        message_class=ProactiveMessageClass.URGENT,
        channels=[
            ChannelConfig(channel_type=NotificationChannel.INAPP),
            ChannelConfig(channel_type=NotificationChannel.TELEGRAM),
        ],
        created_at=request.created_at,
    )
    seams.capture.assert_called_once_with(
        UserId(ME),
        TaskResultDelivered(
            delivered=True,
            platform="telegram",
            trigger_type="schedule",
            recurring=True,
            destination="chat_app",
            destination_basis="priority",
        ),
    )
    assert await held_items(ME) == []


async def test_a_result_for_the_brief_is_held_line_by_line(world: World, seams: Seams) -> None:
    task = await _task(world, delivery="brief")
    finished = await _finished(task)

    assert await deliver(task, finished, is_repeating=False) is TaskDelivery.BRIEF

    held = await held_items(ME)
    assert {(item.source, item.task_id, item.source_title) for item in held} == {
        (BriefItemSource.TASK, task.id, "Watch fares")
    }
    assert {item.conversation_id for item in held} == {finished.conversation_id}
    assert [item.text for item in held] == [
        "Fares dropped.",
        f"The link: https://gaia.test/{ME}<NEW_MESSAGE_BREAK>Book it?",
    ]
    seams.notify.assert_not_awaited()


async def test_a_result_for_a_brief_that_does_not_come_is_sent_now(
    world: World, seams: Seams
) -> None:
    seams.briefs.side_effect = None
    seams.briefs.return_value = False
    task = await _task(world, delivery="brief")

    assert await deliver(task, await _finished(task), is_repeating=False) is TaskDelivery.NOW

    seams.notify.assert_awaited_once()
    # No app was named, so the message finds the user where they are.
    assert last_await(seams.notify).args[0].channels == []


@pytest.mark.parametrize(
    ("delivery", "ended", "went"),
    [
        ("silent", {}, TaskDelivery.SILENT),
        ("now", {"asked": True}, None),
        ("now", {"nothing_for_user": True}, None),
        ("now", {"reply": ReplyOutcome.SILENT}, None),
        ("silent", {"nothing_for_user": True}, None),
    ],
)
async def test_what_is_not_for_the_user_is_neither_sent_nor_held(
    world: World, seams: Seams, delivery: str, ended: dict[str, object], went: TaskDelivery | None
) -> None:
    task = await _task(world, delivery=delivery)

    assert await deliver(task, await _finished(task, **ended), is_repeating=True) is went

    seams.notify.assert_not_awaited()
    seams.capture.assert_not_called()
    assert await held_items(ME) == []


async def test_a_question_is_put_in_the_tasks_chat_in_the_runs_own_words(
    world: World, seams: Seams
) -> None:
    task = await _task(world, delivery="now")
    asked = "I found two venues.\n\nRiverside or Garden house? LINK"
    finished = await _finished(task, asked=True, result_text=asked)

    await deliver(task, finished, is_repeating=False)

    _, chat, owner, notice = last_await(seams.accept).args
    assert (chat, owner) == (finished.conversation_id, ME)
    assert isinstance(notice, Notice)
    assert notice.id == "asked:run-1"
    assert notice.text == (
        f"I found two venues.\n\nRiverside or Garden house? https://gaia.test/{ME}"
    )
    seams.notify.assert_not_awaited()


async def _ran(task: TaskDocument, minutes_ago: int, **fields: object) -> TaskRunDocument:
    given = {
        "id": f"run-{minutes_ago}",
        "user_id": ME,
        "task_id": task.id,
        "cause": RunCause.MANUAL,
        "status": OK.status,
        "started_at": NOW - minutes_ago * MINUTE,
        "completed_at": NOW,
    }
    return await task_run_repository.create(TaskRunDocument.model_validate({**given, **fields}))


async def test_a_write_up_reads_the_tasks_rules_its_facts_and_its_last_runs(world: World) -> None:
    """The run being told of is not one of the last ones, and long rules are cut at their limit."""
    rules, facts = "- Be brief. " * 400, "- Flight: AB12. " * 400
    task = await _task(world)
    await task_repository.write_note(
        task.id,
        TaskDocumentKind.CANVAS,
        f"# Fares\n\n## {CANVAS_STANDING_RULES_SECTION}\n{rules}\n\n"
        f"## {CANVAS_KEY_DETAILS_SECTION}\n{facts}\n",
    )
    other = await _task(world)
    await _ran(other, 1, id="run-of-another", summary="Another task's")
    past = [
        await _ran(task, 60 + number, summary=None if number == 2 else f"Told {number}")
        for number in range(1, TASK_RUN_HISTORY + 3)
    ]
    # Runs that never started told them nothing, however many came since.
    for number in range(1, 3 * TASK_RUN_HISTORY):
        await _ran(task, number, status="skipped", end_reason=RunEndReason.UNPAID)
    await _ran(
        task, 0, status="running", completed_at=None, lease_expires_at=NOW, summary="This one"
    )
    run = todo_run().model_copy(update={"run_id": "run-0", "title": task.title, "runs_once": True})

    assert await write_up_note(run, task) == task_delivery_note(
        "Watch fares",
        rules[:STANDING_RULES_MAX_CHARS],
        facts[:DELIVERY_KEY_DETAILS_MAX_CHARS],
        runs_once=True,
        run_history=[
            f"- {each.started_at.isoformat()} kept quiet: {each.summary or 'nothing written down'}"
            for each in reversed(past[:TASK_RUN_HISTORY])
        ],
    )


async def test_a_task_with_no_notes_yet_is_written_up_by_the_defaults(world: World) -> None:
    task = await _task(world)
    # One that never ran told them nothing.
    await _ran(task, 1, status="skipped", end_reason=RunEndReason.UNPAID, summary="Unpaid")
    run = todo_run().model_copy(update={"run_id": "run-0", "title": task.title})

    assert await write_up_note(run, task) == task_delivery_note(
        "Watch fares", None, None, runs_once=False, run_history=[]
    )
