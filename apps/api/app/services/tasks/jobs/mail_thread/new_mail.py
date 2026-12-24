"""A new mail drafted for a followed thread that sent the user on to somebody else: hearing it sent, and what then.

It opens a thread of its own, so nothing on the followed one says it went out. The task listens
there too while the draft waits; once it is sent, that thread is followed like any other.
"""

from app.constants.tasks import TaskAssignee, TaskDocumentKind, TaskOrigin
from app.constants.triggers import GMAIL_THREAD_MAIL_TRIGGER_NAMES
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.unit_of_work import unit_of_work
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.mail_thread_models import MailThread, SavedDraft
from app.models.task_models import TaskDocument, TaskExtras, TaskTriggerUpdate
from app.models.trigger_subscription_models import ConditionMatch
from app.schemas.tasks import TaskCreateRequest
from app.services.canvas_markdown import starting_canvas
from app.services.tasks.jobs.mail_thread.facts import thread_of
from app.services.tasks.ref_watch_spec import on_mail_thread
from app.services.tasks.threads import Opening, open_thread


@unit_of_work
async def listen_for_new_mail(task: TaskDocument, draft: SavedDraft | None) -> None:
    """Wake the task on what comes on its thread, and on the one a new mail waiting to be sent opens."""
    own = on_mail_thread(thread_of(task))
    heard = [own]
    if draft is not None and draft.draft_thread_id is not None:
        heard.append(on_mail_thread(draft.draft_thread_id))
    triggers = await task_trigger_repository.for_tasks(task.user_id, [task.id])
    for trigger in triggers.get(task.id, []):
        is_its_mail = trigger.trigger_name in GMAIL_THREAD_MAIL_TRIGGER_NAMES
        if is_its_mail and own in trigger.conditions and trigger.conditions != heard:
            await task_trigger_repository.update(
                trigger.id,
                user_id=task.user_id,
                update=TaskTriggerUpdate(conditions=heard, match=ConditionMatch.ANY),
            )


async def follow_new_mail(task: TaskDocument, kept: MailThread | None, zone_name: str) -> None:
    """Follow the thread of a mail the user has sent, as a task of its own."""
    draft = kept.draft if kept is not None else None
    # pragma: no mutate start — unreachable: what stands as sent is a draft with a thread of its own
    if draft is None or draft.draft_thread_id is None:
        raise ValueError(f"task {task.id} had no new mail waiting to be sent")
    # pragma: no mutate end
    await open_thread(
        task.user_id,
        ExternalRef(
            source=ExternalRefSource.GMAIL_THREAD,
            id=draft.draft_thread_id,
            account=task.external_ref_account,
        ),
        TaskCreateRequest(
            title=task.title,
            assignee=TaskAssignee.GAIA,
            parent_id=task.parent_id,
            delivery=task.delivery,
            reads_only_from_apps=task.reads_only_from_apps,
        ),
        zone_name,
        Opening(
            TaskExtras(
                origin=TaskOrigin.SYSTEM,
                notes={TaskDocumentKind.CANVAS: starting_canvas(task.title)},
            ),
            is_unread=True,
        ),
    )
