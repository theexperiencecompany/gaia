"""Tasks about an email thread: a thread has one task, which wakes on every message in it.

A thread that comes back after its task was finished opens that task again, with its history.
"""

from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from app.constants.task_work import MAX_NEXT_CHECK_AHEAD, THREAD_QUIET_DAYS
from app.constants.tasks import TaskFlag
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.tasks import task_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.models.external_ref_models import ExternalRef
from app.models.task_models import NextStep, TaskDocument, TaskExtras, TaskExtrasUpdate
from app.schemas.tasks import (
    AtTriggerInput,
    EventTriggerInput,
    TaskCreateRequest,
    TaskUpdateRequest,
    TriggerInput,
)
from app.services.briefing.run_times import next_brief_at, user_brief_slots
from app.services.hil.their_words import ByGaia
from app.services.tasks import writing
from app.services.tasks.making import make_task
from app.services.tasks.ref_watch_spec import ref_watch
from app.utils.timezone import Timezone


class OpenedThread(NamedTuple):
    """The task that owns a thread, and how it came to be open."""

    task: TaskDocument
    was_open: bool = False
    came_back: bool = False


async def open_thread(
    user_id: str,
    ref: ExternalRef,
    request: TaskCreateRequest,
    timezone: str,
    extras: TaskExtras,
    step: NextStep,
) -> OpenedThread:
    """Make the one task about ref, or return the one it has, opened again when it was finished."""
    if extras.expires_at is None:
        quiet_until = datetime.now(UTC) + timedelta(days=THREAD_QUIET_DAYS)
        extras = extras.model_copy(update={"expires_at": quiet_until})
    step = await _look_when_it_matters(user_id, request, extras, step, timezone)
    owner = await task_repository.latest_about(user_id, ref)
    if owner is None:
        extras = extras.model_copy(
            update={
                "external_ref": ref,
                "waiting_on": step.waiting_on,
                "waiting_for": step.waiting_for,
            }
        )
        waits_for: list[TriggerInput] = [*_messages_in(ref), AtTriggerInput(run_at=step.check_at)]
        try:
            return OpenedThread(await make_task(user_id, request, timezone, extras, waits_for))
        except AlreadyExistsError:
            # Another run opened one for the thread since; that one owns it.
            owner = await task_repository.latest_about(user_id, ref)
            if owner is None:
                raise
    if owner.completed_at is None:
        return OpenedThread(owner, was_open=True)
    return OpenedThread(await _open_again(owner, request, timezone, extras, step), came_back=True)


@unit_of_work
async def _open_again(
    task: TaskDocument,
    request: TaskCreateRequest,
    timezone: str,
    extras: TaskExtras,
    step: NextStep,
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
        by_gaia=ByGaia(extras.source_conversation_id),
    )
    await writing.update_extras(
        task.user_id,
        task.id,
        TaskExtrasUpdate(
            flags=extras.flags, parent_id=request.parent_id, expires_at=extras.expires_at
        ),
    )
    await writing.wait_until(task.user_id, task.id, step)
    opened = await task_repository.get(task.id, user_id=task.user_id)
    if opened is None:
        # pragma: no mutate start — unreachable: this transaction holds the row it just wrote
        raise LookupError(f"task {task.id} vanished while it was opened again")
        # pragma: no mutate end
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


async def _look_when_it_matters(
    user_id: str,
    request: TaskCreateRequest,
    extras: TaskExtras,
    step: NextStep,
    timezone: str,
) -> NextStep:
    """Return the first look at mail that asks for something done: its deadline, or the next brief.

    A guessed hour would wake GAIA for nothing; any other thread keeps the step it came with.
    """
    if TaskFlag.ACTION_NEEDED not in extras.flags:
        return step
    now = datetime.now(UTC)
    if request.due is not None:
        zone = Timezone.parse_strict(request.due.timezone or timezone).tzinfo
        deadline = datetime.combine(
            request.due.on, request.due.time or datetime.min.time(), tzinfo=zone
        ).astimezone(UTC)
        if deadline > now:
            return step.model_copy(update={"check_at": min(deadline, now + MAX_NEXT_CHECK_AHEAD)})
    user = await user_repository.get(user_id)
    if user is None:
        raise LookupError(f"cannot plan a mail task for unknown user {user_id}")
    schedule = (await briefing_state_repository.state_for(user_id)).schedule
    brief = next_brief_at(
        user_brief_slots(user, schedule), now.astimezone(Timezone.parse_strict(timezone).tzinfo)
    )
    return step if brief is None else step.model_copy(update={"check_at": brief})
