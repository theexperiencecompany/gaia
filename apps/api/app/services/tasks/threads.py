"""Tasks about an email thread: a thread has one task, which wakes on every message in it.

A thread that comes back after its task was finished opens that task again, with its history. This
is the one door: a thread that is gone, or only GAIA's own mail, is never followed.
"""

from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from app.constants.mail_threads import THREAD_QUIET
from app.constants.task_work import WaitingOn
from app.constants.tasks import TaskFlag
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.external_ref_models import ExternalRef
from app.models.mail_thread_models import MailThread, ThreadState
from app.models.task_models import (
    NextStep,
    TaskDocument,
    TaskExtras,
    TaskExtrasUpdate,
    TaskUpdate,
)
from app.schemas.tasks import (
    AtTriggerInput,
    EventTriggerInput,
    TaskCreateRequest,
    TaskUpdateRequest,
    TriggerInput,
)
from app.services.hil.their_words import ByGaia
from app.services.mail.thread_reader import HeadMessage, read_head
from app.services.tasks import writing
from app.services.tasks.engine.next_look import look_at
from app.services.tasks.errors import rule_broken
from app.services.tasks.jobs.mail_thread.states import state_of_flags
from app.services.tasks.jobs.mail_thread.timing import closes_at, nudge_at
from app.services.tasks.making import make_task
from app.services.tasks.ref_watch_spec import ref_watch
from app.utils.timezone import Timezone

#: When a thread nobody has read yet is looked at.
_LOOK_SOON = timedelta(seconds=30)


class OpenedThread(NamedTuple):
    """The task that owns a thread, and how it came to be open."""

    task: TaskDocument
    was_open: bool = False
    came_back: bool = False


class Opening(NamedTuple):
    """What whoever opens a thread already knows of it."""

    extras: TaskExtras
    #: A look somebody wants at a time of theirs.
    step: NextStep | None = None
    #: Nobody read the thread yet, so it is looked at right away; else only later mail is news.
    is_unread: bool = False


async def open_thread(
    user_id: str, ref: ExternalRef, request: TaskCreateRequest, timezone: str, opening: Opening
) -> OpenedThread:
    """Make the one task about ref, or return the one it has, opened again when it was finished.

    With no look asked for, only an unanswered message of the user's is looked at again. Refused
    when Gmail has no such thread or only GAIA wrote on it.
    """
    owner = await task_repository.latest_about(user_id, ref)
    if owner is not None and owner.completed_at is None:
        return OpenedThread(owner, was_open=True)
    head = await read_head(user_id, ref.id, ref.account)
    if head is None or head.newest is None:
        raise rule_broken("Gmail has no thread with that id. Pass the thread id, not a message id")
    if head.is_only_gaias:
        raise rule_broken("Only GAIA itself wrote on this thread, so there is nothing to follow")
    start = _starts_as(request, timezone, opening, head.newest)
    if opening.is_unread:
        start = start._replace(look_at=datetime.now(UTC) + _LOOK_SOON)
    if owner is None:
        try:
            made = await _make(user_id, ref, request, timezone, start)
        except AlreadyExistsError:
            # Another run opened one for the thread since; that one owns it.
            owner = await task_repository.latest_about(user_id, ref)
            if owner is None:
                raise
            return OpenedThread(owner, was_open=True)
        if not opening.is_unread:
            await _keep_read_up_to(made, head.newest)
        return OpenedThread(made)
    read_up_to = None if opening.is_unread else head.newest
    opened = await _open_again(owner, request, timezone, start, read_up_to)
    return OpenedThread(opened, came_back=True)


class _Start(NamedTuple):
    """How a thread's task begins: what GAIA sets on it, and when it is looked at if no mail comes."""

    extras: TaskExtras
    look_at: datetime | None


def _starts_as(
    request: TaskCreateRequest,
    timezone: str,
    opening: Opening,
    newest: HeadMessage,
) -> _Start:
    extras, step = opening.extras, opening.step
    now = datetime.now(UTC)
    zone = Timezone.parse_strict(timezone).tzinfo
    flags = extras.flags or ([TaskFlag.WAITING_FOR_REPLY] if newest.is_own else [])
    state = state_of_flags(flags) or ThreadState.NEEDS_REPLY
    look = step.check_at if step is not None else None
    if look is None and newest.is_own:
        look = nudge_at(newest.at, now, zone)
    act_by = request.due.on if request.due is not None else None
    lets_go = closes_at(state, now, zone, act_by=act_by)
    if look is not None:
        lets_go = max(lets_go, look + THREAD_QUIET)
    return _Start(
        extras.model_copy(
            update={
                "flags": flags,
                "waiting_on": WaitingOn.EVENT,
                "waiting_for": step.waiting_for if step is not None else extras.waiting_for,
                "expires_at": extras.expires_at or lets_go,
            }
        ),
        look,
    )


async def _make(
    user_id: str, ref: ExternalRef, request: TaskCreateRequest, timezone: str, start: _Start
) -> TaskDocument:
    waits_for: list[TriggerInput] = [*_messages_in(ref)]
    if start.look_at is not None:
        waits_for.append(AtTriggerInput(run_at=start.look_at))
    extras = start.extras.model_copy(update={"external_ref": ref})
    return await make_task(user_id, request, timezone, extras, waits_for)


async def _keep_read_up_to(task: TaskDocument, newest: HeadMessage) -> None:
    """Note that whoever opened the task has read the thread so far, so only later mail is news."""
    before = await task_repository.mail_thread(task.id) or MailThread(last_message_id=newest.id)
    await task_repository.keep_mail_thread(
        task.id, before.model_copy(update={"last_message_id": newest.id})
    )


@unit_of_work
async def _open_again(
    task: TaskDocument,
    request: TaskCreateRequest,
    timezone: str,
    start: _Start,
    read_up_to: HeadMessage | None,
) -> TaskDocument:
    """Open a finished thread task as this request asks; its notes, runs and chat stay."""
    said = {"title", "priority", "due", "delivery", "reads_only_from_apps"}
    if request.body:
        said.add("body")
    await writing.update_task(
        task.user_id,
        task.id,
        TaskUpdateRequest(is_done=False, **{name: getattr(request, name) for name in said}),
        timezone,
        by_gaia=ByGaia(start.extras.source_conversation_id),
    )
    await writing.update_extras(
        task.user_id,
        task.id,
        TaskExtrasUpdate(
            flags=start.extras.flags,
            parent_id=request.parent_id,
            expires_at=start.extras.expires_at,
        ),
    )
    opened = await task_repository.update(
        task.id,
        user_id=task.user_id,
        update=TaskUpdate(waiting_on=WaitingOn.EVENT, waiting_for=start.extras.waiting_for),
    )
    if opened is None:
        # pragma: no mutate start — unreachable: this transaction holds the row it just wrote
        raise LookupError(f"task {task.id} vanished while it was opened again")
        # pragma: no mutate end
    if start.look_at is not None:
        triggers = await task_trigger_repository.for_tasks(task.user_id, [task.id])
        await look_at(opened, start.look_at, triggers.get(task.id, []))
    if read_up_to is not None:
        await _keep_read_up_to(opened, read_up_to)
    return opened


def _messages_in(ref: ExternalRef) -> list[EventTriggerInput]:
    """Return what tells of every message in a thread, theirs and the user's own."""
    watch = ref_watch(ref)
    if watch is None:
        return []
    return [
        EventTriggerInput(
            trigger_name=name,
            conditions=list(watch.conditions),
            account_id=watch.account_id,
        )
        for name in watch.trigger_names
    ]
