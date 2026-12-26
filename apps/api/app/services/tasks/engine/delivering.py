"""Telling the user what a run found: now, in their next brief, or not at all."""

from collections.abc import Sequence
from typing import Final

from app.agents.core.background.todo_run import FinishedTodoRun
from app.agents.prompts.comms_prompts import task_delivery_note
from app.constants.briefing import BriefItemSource
from app.constants.notifications import NotificationKind, ProactiveMessageClass
from app.constants.task_work import (
    CANVAS_KEY_DETAILS_SECTION,
    CANVAS_STANDING_RULES_SECTION,
    DELIVERY_KEY_DETAILS_MAX_CHARS,
    STANDING_RULES_MAX_CHARS,
)
from app.constants.tasks import TASK_RUN_HISTORY, TaskDelivery, TaskDocumentKind
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.conversation_log_models import Notice, TodoRun
from app.models.notification.details_models import TaskNotification
from app.models.notification.notification_models import (
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
    NotificationStatus,
    notification_id,
)
from app.models.outbox_models import Owed, TaskMessage
from app.models.task_models import TaskDocument, TaskRunDocument
from app.models.workflow_models import TriggerType
from app.services.analytics_service import capture
from app.services.briefing.held import (
    HeldSource,
    brief_carries_today,
    brief_will_carry,
    hold_for_brief,
)
from app.services.canvas_markdown import section_body
from app.services.conversation.log import accept
from app.services.conversation.runtime import runtime_ports
from app.services.conversation_service import get_or_create_task_conversation
from app.services.delivery.chat_channel import proactive_destination
from app.services.links.placeholders import resolve_link_placeholders
from app.services.notification.link_buttons import link_button
from app.services.notification.orchestrator import Notified
from app.services.notification_service import notification_service
from app.services.tasks.ask_buttons import answer_buttons
from app.services.tasks.ask_link import ask_link
from app.services.tasks.engine.channels import named_channels
from app.utils.message_breaks import split_message_bubbles
from shared.py.analytics import UserId
from shared.py.analytics.catalog.tasks import TaskResultDelivered
from shared.py.conversation_wire import ReplyOutcome

#: How a past run's message went, as the next one's write-up reads it.
_TOLD_BY: Final = {
    TaskDelivery.NOW: "sent",
    TaskDelivery.BRIEF: "held for their brief",
    TaskDelivery.SILENT: "kept in the task, never sent",
}


async def _keep_the_question(task: TaskDocument, finished: FinishedTodoRun) -> None:
    """Put what the run found and asked in the task's chat, where the user reads on and can answer."""
    await accept(
        runtime_ports(),
        finished.conversation_id,
        task.user_id,
        Notice(
            id=f"asked:{finished.run_id}",
            text=await resolve_link_placeholders(task.user_id, finished.result_text),
            origin=f'task "{task.title}" (id {task.id}), which waits on the answer',
        ),
    )


async def deliver(
    task: TaskDocument, finished: FinishedTodoRun, *, is_repeating: bool
) -> TaskDelivery | None:
    """Send what a run found the way the task says; return how it went, None when there was nothing to say.

    The alert's id comes from the run, so delivering it again after a crash sends nothing twice.
    """
    if finished.asked:
        await _keep_the_question(task, finished)
        return None
    if finished.nothing_for_user or finished.reply is not ReplyOutcome.ANSWERED:
        return None
    can_wait = await task_event_repository.can_wait(finished.run_id)
    is_in_brief = (
        await brief_will_carry(task.user_id)
        if can_wait
        else task.delivery is TaskDelivery.BRIEF and await brief_carries_today(task.user_id)
    )
    if task.delivery is TaskDelivery.SILENT or (can_wait and not is_in_brief):
        # Its chat has it, and no news that can wait is worth a message of its own.
        return TaskDelivery.SILENT
    message = await resolve_link_placeholders(task.user_id, finished.write_up)
    if is_in_brief:
        await hold_for_brief(
            task.user_id,
            HeldSource(BriefItemSource.TASK, task.id, task.title, finished.conversation_id),
            message.splitlines(),
        )
        return TaskDelivery.BRIEF
    notified = await _notify(
        task,
        notification_id(task.user_id, "task_run", finished.run_id),
        message,
        finished.message_class,
    )
    _count_delivery(task, notified, finished.trigger_type, is_repeating=is_repeating)
    return TaskDelivery.NOW


async def as_read(user_id: str, write_up: str) -> str:
    """Return a run's message as one text the user can read again later, its links real."""
    message = await resolve_link_placeholders(user_id, write_up)
    return "\n\n".join(split_message_bubbles(message))


@unit_of_work
async def owe_result(task: TaskDocument, lines: Sequence[str], owed: TaskMessage) -> None:
    """Have what a fixed job found reach the user the way the task says: in today's brief, now, or not at all.

    owed is the message it is when no brief carries it.
    """
    if task.delivery is TaskDelivery.SILENT:
        return
    if task.delivery is TaskDelivery.BRIEF and await brief_carries_today(task.user_id):
        chat_id = await get_or_create_task_conversation(task.user_id, task.id, task.title)
        await hold_for_brief(
            task.user_id, HeldSource(BriefItemSource.TASK, task.id, task.title, chat_id), lines
        )
        return
    await outbox_repository.add(
        [Owed(payload=owed, key=f"{task.id}:{owed.about}")], user_id=task.user_id
    )


async def send_message(owed: TaskMessage) -> None:
    """Say what a task's own code wrote, in the task's chat, where a reply reaches GAIA, and where they read."""
    task = await task_repository.get(owed.task_id, user_id=owed.user_id)
    if task is None:
        return
    await accept(
        runtime_ports(),
        await get_or_create_task_conversation(task.user_id, task.id, task.title),
        task.user_id,
        Notice(
            id=f"task_message:{task.id}:{owed.about}",
            text=owed.message,
            origin=f'task "{task.title}" (id {task.id})',
        ),
    )
    notified = await _notify(
        task,
        notification_id(task.user_id, "task_message", task.id, owed.about),
        owed.message,
        owed.message_class,
    )
    _count_delivery(task, notified, owed.trigger_type, is_repeating=False)


async def _notify(
    task: TaskDocument, id_: str, message: str, message_class: ProactiveMessageClass
) -> Notified:
    """Send a task's message to the app the user named for it, or the one they read."""
    waits_for_them = await task_ask_repository.get(task.id, user_id=task.user_id) is not None
    return await notification_service.notify(
        NotificationRequest(
            id=id_,
            user_id=task.user_id,
            source=NotificationSourceEnum.BACKGROUND_JOB,
            content=NotificationContent(
                title=task.title,
                body="\n\n".join(split_message_bubbles(message)),
                actions=[link_button(ask_link(task.user_id))] if waits_for_them else None,
                answers=(
                    await answer_buttons(task.user_id, task.id, message) if waits_for_them else []
                ),
            ),
            details=TaskNotification(kind=NotificationKind.TASK, task_id=task.id),
            message=message,
            message_class=message_class,
            channels=named_channels(task.delivery_channel),
        )
    )


def _count_delivery(
    task: TaskDocument, notified: Notified, trigger_type: TriggerType, *, is_repeating: bool
) -> None:
    capture(
        UserId(task.user_id),
        TaskResultDelivered(
            delivered=notified.record.status is NotificationStatus.DELIVERED,
            platform=notified.chat_app.value if notified.chat_app else None,
            trigger_type=trigger_type.value,
            recurring=is_repeating,
            **proactive_destination(notified.target),
        ),
    )


async def write_up_note(run: TodoRun, task: TaskDocument) -> str:
    """Return how the reply that reports a run is written: when to send it, and by which of the user's rules."""
    notes = {note.kind: note.body for note in await task_repository.notes(task.id)}
    canvas = notes.get(TaskDocumentKind.CANVAS)
    past = await task_run_repository.that_ran(
        task.user_id, task.id, limit=TASK_RUN_HISTORY, besides=run.run_id
    )
    return task_delivery_note(
        run.title,
        _section(canvas, CANVAS_STANDING_RULES_SECTION, STANDING_RULES_MAX_CHARS),
        _section(canvas, CANVAS_KEY_DETAILS_SECTION, DELIVERY_KEY_DETAILS_MAX_CHARS),
        runs_once=run.runs_once,
        run_history=[
            f"- {each.started_at.isoformat()} {_what_was_told(each)}" for each in reversed(past)
        ],
    )


def _what_was_told(run: TaskRunDocument) -> str:
    if run.status != "success":
        return "broke before it had anything to say"
    how = "kept quiet" if run.delivery is None else _TOLD_BY[run.delivery]
    return f"{how}: {run.summary or 'nothing written down'}"


def _section(canvas: str | None, heading: str, max_chars: int) -> str | None:
    body = section_body(canvas, heading)
    return body[:max_chars] if body else None
