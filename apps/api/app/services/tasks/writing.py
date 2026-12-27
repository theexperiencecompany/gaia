"""Changing tasks. Each public function is one transaction: it all happens or none of it does."""

from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
import secrets
from types import MappingProxyType
from typing import TypedDict

from app.constants.task_work import TaskCompleter
from app.constants.tasks import (
    TASK_CHECKLIST_MAX,
    TASK_TRIGGERS_MAX,
    TaskAssignee,
    TaskDelivery,
    TaskOrigin,
    TriggerKind,
    TriggerSetter,
    TriggerStatus,
    WatchTemplate,
    WebhookSigning,
)
from app.constants.trigger_gates import GateAuthor
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.integrations import integration_repository
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import new_task_id, task_repository
from app.db.unit_of_work import unit_of_work
from app.models.external_ref_models import ExternalRefSource
from app.models.outbox_models import Owed, TaskOffer
from app.models.scheduler_models import DeactivationReason
from app.models.task_ask_models import LinkAnswer
from app.models.task_models import (
    ChecklistItem,
    EveryWeeks,
    NextStep,
    TaskDocument,
    TaskExtras,
    TaskExtrasUpdate,
    TaskTriggerDocument,
    TaskTriggerUpdate,
    TaskUpdate,
)
from app.models.trigger_gate_models import AuthoredGate
from app.schemas.tasks import (
    AtTriggerInput,
    ChecklistItemUpdateRequest,
    DueInput,
    EventTriggerInput,
    FollowTriggerInput,
    ScheduleTriggerInput,
    TaskCreateRequest,
    TaskUpdateRequest,
    TriggerInput,
    WatchTriggerInput,
    WebhookTriggerInput,
)
from app.services.briefing.errors import refuse_a_missing_brief
from app.services.conversation_service import delete_task_conversations
from app.services.hil.their_words import ByGaia, words_end_at, words_once_reworded
from app.services.runtime.secrets_store import seal
from app.services.tasks.answered import keep_last_answer
from app.services.tasks.clocks import monday_of, next_time
from app.services.tasks.engine.arriving import tell_followers
from app.services.tasks.engine.asking import stop_asking
from app.services.tasks.engine.closing import close
from app.services.tasks.engine.next_look import look_at
from app.services.tasks.engine.pausing import start_again, stop
from app.services.tasks.engine.stopping import stop_work_on, stop_work_once_saved
from app.services.tasks.errors import rule_broken, task_not_found
from app.services.tasks.keeping_up import count, state_changed, told_at_once, words_changed
from app.services.tasks.listeners import Agreed, Listening, forget, let_go, listen_for
from app.services.tasks.reading import require_task, start_of, user_today
from app.services.tasks.watching.beginning import Watching
from app.utils.timezone import Timezone
from shared.py.analytics.catalog.tasks import (
    TaskCreated,
    TaskDeleted,
    TaskFinished,
    TaskResultRead,
    TaskUpdated,
)
from shared.py.ids import new_object_id

#: The fields of an edit that are columns of the task as they stand.
_PLAIN_FIELDS = frozenset(
    {
        "title",
        "body",
        "assignee",
        "priority",
        "is_reminder",
        "delivery",
        "delivery_channel",
        "reads_only_from_apps",
        "icon",
        "icon_color",
        "seen_run_id",
    }
)
#: Columns an edit may not clear: null there means nothing, so it is refused, not stored.
_NEVER_NULL = ("title", "assignee", "priority", "is_reminder", "delivery", "reads_only_from_apps")


@unit_of_work
async def create_task(
    user_id: str,
    request: TaskCreateRequest,
    timezone: str,
    agreed: Mapping[int, Agreed] = MappingProxyType({}),
    extras: TaskExtras = TaskExtras(),
    waits_for: Sequence[TriggerInput] = (),
) -> TaskDocument:
    """Make a task with its triggers, checklist and apps.

    waits_for is what GAIA itself listens for to go on; agreed counts it after the user's triggers.
    """
    if request.parent_id is not None:
        await _require_parent(user_id, request.parent_id)
    _hold_the_rules(request, {trigger.kind for trigger in (*request.triggers, *waits_for)})
    ref = extras.external_ref
    # GAIA words what it makes in a chat, and names a mail thread after the mail.
    is_worded_by_gaia = extras.origin is TaskOrigin.CHAT or (
        ref is not None and ref.source is ExternalRefSource.GMAIL_THREAD
    )
    draft = TaskDocument.model_validate(
        {
            **extras.model_dump(exclude={"external_ref", "notes"}),
            **request.model_dump(
                include=set(TaskDocument.model_fields)
                & set(TaskCreateRequest.model_fields) - {"body", "delivery_channel"}
            ),
            **_due_columns(request.due, timezone),
            "id": new_task_id(),
            "user_id": user_id,
            "worded_through_seq": await words_end_at(extras.source_conversation_id, user_id)
            if is_worded_by_gaia
            else None,
            "external_ref_source": ref.source if ref is not None else None,
            "external_ref_id": ref.id if ref is not None else None,
            "external_ref_account": ref.account if ref is not None else None,
            "body": request.body or None,
            # The brief and the task itself are no chat app: only what is told now can go to one.
            "delivery_channel": request.delivery_channel
            if request.delivery is TaskDelivery.NOW
            else None,
        }
    )
    task = await task_repository.create(draft)
    await _require_apps(user_id, request.app_ids)
    await task_repository.replace_apps(task.id, request.app_ids)
    await task_repository.add_checklist_items(
        task.id, [ChecklistItem(id=new_object_id(), title=title) for title in request.checklist]
    )
    for kind, body in extras.notes.items():
        await task_repository.write_note(task.id, kind, body)
    now = datetime.now(UTC)
    for position, trigger in enumerate(request.triggers):
        await _insert_trigger(task, trigger, timezone, now, agreed.get(position))
    for position, trigger in enumerate(waits_for, start=len(request.triggers)):
        await _insert_trigger(
            task, trigger, timezone, now, agreed.get(position), set_by=TriggerSetter.GAIA
        )
    if task.assignee is TaskAssignee.USER and task.origin is TaskOrigin.APP:
        await outbox_repository.add(
            [Owed(payload=TaskOffer(user_id=user_id, task_id=task.id), key=task.id)],
            user_id=user_id,
        )
    words_changed(user_id, task.id)
    count(
        user_id,
        TaskCreated(
            assignee=task.assignee.value,
            origin=(task.origin or TaskOrigin.APP).value,
            is_reminder=task.is_reminder,
            has_due_date=task.due_on is not None,
            is_subtask=task.parent_id is not None,
            trigger_kinds=sorted({trigger.kind.value for trigger in request.triggers}),
        ),
    )
    return task


@unit_of_work
async def update_task(
    user_id: str,
    task_id: str,
    request: TaskUpdateRequest,
    timezone: str,
    by: TaskCompleter = TaskCompleter.USER,
    by_gaia: ByGaia | None = None,
) -> None:
    """Apply an edit: fields left out stay, fields sent as null are cleared.

    by names who ticked it; by_gaia says GAIA made the edit, so a title in it is GAIA's wording.
    """
    task = await _lock(user_id, task_id)
    sent = request.model_fields_set
    changes = _edited_columns(request, timezone) | await _whose_wording(task, request, by_gaia)
    await _tell_differently(task, request.delivery)
    if request.assignee is not None and request.assignee is not task.assignee:
        changes |= _handover(request.assignee)
        await _drop_gaia_waits(user_id, task_id)
    triggers = (await task_trigger_repository.for_tasks(user_id, [task_id])).get(task_id, [])
    changes |= await _switches(task, triggers, request, timezone)
    _hold_the_rules(task.model_copy(update=changes), {trigger.kind for trigger in triggers})
    is_finished = (
        bool(request.is_done) and task.completed_at is None and "last_done_at" not in changes
    )
    if changes:
        updated = await task_repository.update(
            task_id, user_id=user_id, update=TaskUpdate.model_validate(changes)
        )
        if updated is None:
            raise task_not_found(task_id)
    if request.title is not None and request.title != task.title:
        await conversation_repository.retitle_task_chat(user_id, task_id, request.title)
    if is_finished:
        await close(task, by, datetime.now(UTC))
    await _take_gaia_off(task, request, by_gaia)
    if "app_ids" in sent:
        await _require_apps(user_id, request.app_ids or [])
        await task_repository.replace_apps(task_id, request.app_ids or [])
    if sent & {"title", "body"}:
        words_changed(user_id, task_id)
    else:
        state_changed(user_id)
    if edited := sorted(sent - {"is_done", "seen_run_id"}):
        count(user_id, TaskUpdated(fields=edited))


async def _take_gaia_off(
    task: TaskDocument, request: TaskUpdateRequest, by_gaia: ByGaia | None
) -> None:
    """End what GAIA does on a task switched off or taken back, unless that very work said so."""
    is_taken_back = request.assignee is TaskAssignee.USER and task.assignee is not TaskAssignee.USER
    if is_taken_back:
        await stop_asking(task, new_object_id())
    if not (is_taken_back or request.is_paused):
        return
    if by_gaia is not None and by_gaia.conversation_id is not None:
        own_chat = await conversation_repository.find_task_conversation_id(task.user_id, task.id)
        if by_gaia.conversation_id == own_chat:
            return
    stop_work_once_saved(task.user_id, task.id)


async def _whose_wording(
    task: TaskDocument, request: TaskUpdateRequest, by_gaia: ByGaia | None
) -> dict[str, object]:
    """Return who an edit leaves the title worded by; nothing when it leaves that be."""
    is_retitled = request.title is not None and request.title != task.title
    is_reopened = request.is_done is False and task.completed_at is not None
    if by_gaia is not None:
        if not (is_retitled or is_reopened):
            return {}
        chat_id, ends_at = await words_once_reworded(task, by_gaia, is_new_work=is_reopened)
        # A rename takes the title from them, not what they had asked for; new work is asked for anew.
        theirs = task.title if task.worded_through_seq is None else task.title_they_wrote
        return {
            "source_conversation_id": chat_id,
            "worded_through_seq": ends_at,
            "title_they_wrote": None if is_reopened else theirs,
        }
    # Handing GAIA a task is a choice made with its title in front of them.
    is_handed_over = (
        request.assignee is TaskAssignee.GAIA and task.assignee is not TaskAssignee.GAIA
    )
    if not (is_retitled or is_handed_over):
        return {}
    return {"worded_through_seq": None, "title_they_wrote": None}


async def _tell_differently(task: TaskDocument, delivery: TaskDelivery | None) -> None:
    """Hold a new way of telling to what there is, and tell at once what the old one held back."""
    if delivery is None or delivery is task.delivery:
        return
    await refuse_a_missing_brief(task.user_id, delivery)
    if delivery is TaskDelivery.NOW:
        await told_at_once(task.user_id, task.id)


def _edited_columns(request: TaskUpdateRequest, timezone: str) -> dict[str, object]:
    """Return the columns an edit sets by itself, whatever the task was."""
    sent = request.model_fields_set
    for name in _NEVER_NULL:
        if name in sent and getattr(request, name) is None:
            raise rule_broken(f"{name} can't be empty")
    changes: dict[str, object] = {}
    changes.update(request.model_dump(include=set(sent & _PLAIN_FIELDS)))
    if "body" in sent:
        changes["body"] = request.body or None
    if request.dismisses_suggestion:
        changes["suggestion"] = None
    if "due" in sent:
        # A new moment has not rung yet.
        changes |= {**_due_columns(request.due, timezone), "reminded_at": None, "reminder_count": 0}
    if request.delivery not in (None, TaskDelivery.NOW):
        changes["delivery_channel"] = None
    return changes


@unit_of_work
async def switch_off_for(user_id: str, task_id: str, reason: DeactivationReason) -> None:
    """Switch a task off for a reason of GAIA's, whoever had it off before."""
    task = await _lock(user_id, task_id)
    if task.completed_at is not None or task.pause_reason is reason:
        return
    await task_repository.update(
        task_id,
        user_id=user_id,
        update=TaskUpdate(paused_at=task.paused_at or datetime.now(UTC), pause_reason=reason),
    )
    if task.is_live:
        await stop(task)
    state_changed(user_id)


async def delete_task(user_id: str, task_id: str) -> None:
    """Delete a task with its subtasks, triggers and runs; what GAIA is doing on them ends first."""
    children = await task_repository.list_children(user_id, task_id)
    # Before anything is deleted: a Stop is heard through the task's own chat.
    for each in (task_id, *(child.id for child in children)):
        await stop_work_on(user_id, each)
    await _delete(user_id, task_id, children)


@unit_of_work
async def _delete(user_id: str, task_id: str, children: Sequence[TaskDocument]) -> None:
    listening = await task_trigger_repository.for_tasks(
        user_id, [task_id, *(child.id for child in children)]
    )
    await let_go([trigger for triggers in listening.values() for trigger in triggers])
    await delete_task_conversations(user_id, [task_id, *(child.id for child in children)])
    if not await task_repository.delete(task_id, user_id=user_id):
        raise task_not_found(task_id)
    count(user_id, TaskDeleted())
    state_changed(user_id)


@unit_of_work
async def mark_read(user_id: str, task_id: str) -> None:
    """Put away what a finished task made, now that the user has read it; saying so twice is fine."""
    await require_task(user_id, task_id)
    if await task_ask_repository.was_read(user_id, task_id):
        count(user_id, TaskResultRead())
        await keep_last_answer(user_id, task_id, LinkAnswer.YES, [task_id])
        state_changed(user_id)


@unit_of_work
async def add_trigger(
    user_id: str,
    task_id: str,
    trigger: TriggerInput,
    timezone: str,
    agreed: Agreed | None = None,
    set_by: TriggerSetter = TriggerSetter.USER,
) -> TaskTriggerDocument:
    """Give a task one more thing that starts it."""
    task = await _lock(user_id, task_id)
    existing = (await task_trigger_repository.for_tasks(user_id, [task_id])).get(task_id, [])
    if len(existing) >= TASK_TRIGGERS_MAX:
        raise rule_broken(f"A task can have {TASK_TRIGGERS_MAX} triggers at most")
    _hold_the_rules(task, {trigger.kind, *(other.kind for other in existing)})
    stored = await _insert_trigger(
        task, trigger, timezone, datetime.now(UTC), agreed, set_by=set_by
    )
    state_changed(user_id)
    return stored


@unit_of_work
async def replace_trigger(
    user_id: str,
    task_id: str,
    trigger_id: str,
    trigger: TriggerInput,
    timezone: str,
    agreed: Agreed | None = None,
) -> None:
    """Change when a task starts. The trigger keeps its id and its count of fires."""
    task = await _lock(user_id, task_id)
    stored = await _require_trigger(user_id, task_id, trigger_id)
    if stored.kind is not trigger.kind:
        raise rule_broken("Remove this trigger and add the new kind instead")
    await _refuse_loop(user_id, task_id, trigger)
    if isinstance(trigger, WatchTriggerInput):
        raise rule_broken("Remove this one and add a new one instead")
    if isinstance(trigger, WebhookTriggerInput):
        await _change_signing(stored, trigger)
    await let_go([stored])
    if isinstance(agreed, Listening):
        await task_trigger_repository.set_provider_ids(
            trigger_id, user_id, agreed.provider_trigger_ids
        )
    await task_trigger_repository.update(
        trigger_id,
        user_id=user_id,
        update=TaskTriggerUpdate.model_validate(
            {
                **_trigger_columns(
                    trigger, timezone, datetime.now(UTC), is_live=task.is_live, agreed=agreed
                ),
                "status": TriggerStatus.ACTIVE,
            }
        ),
    )
    state_changed(user_id)


async def replace_all_triggers(
    user_id: str, task_id: str, triggers: Sequence[TriggerInput], timezone: str
) -> None:
    """Make triggers the only ones the user has on a task; the apps are asked first."""
    agreed = await listen_for(user_id, task_id, triggers)
    try:
        await _swap_triggers(user_id, task_id, triggers, timezone, agreed)
    except Exception:
        await forget(user_id, triggers, agreed)
        raise


@unit_of_work
async def _swap_triggers(
    user_id: str,
    task_id: str,
    triggers: Sequence[TriggerInput],
    timezone: str,
    agreed: Mapping[int, Agreed],
) -> None:
    task = await _lock(user_id, task_id)
    existing = (await task_trigger_repository.for_tasks(user_id, [task_id])).get(task_id, [])
    theirs = [trigger for trigger in existing if trigger.set_by is TriggerSetter.USER]
    await let_go(theirs)
    for old in theirs:
        await task_trigger_repository.delete(old.id, user_id=user_id)
    now = datetime.now(UTC)
    for position, trigger in enumerate(triggers):
        await _insert_trigger(task, trigger, timezone, now, agreed.get(position))
    state_changed(user_id)


@unit_of_work
async def remove_trigger(
    user_id: str, task_id: str, trigger_id: str, by: TriggerSetter = TriggerSetter.USER
) -> None:
    """Take one trigger off a task; only GAIA may take off what GAIA set."""
    task = await _lock(user_id, task_id)
    stored = await _require_trigger(user_id, task_id, trigger_id, by)
    existing = (await task_trigger_repository.for_tasks(user_id, [task_id]))[task_id]
    _hold_the_rules(task, {other.kind for other in existing if other.id != trigger_id})
    await let_go([stored])
    await task_trigger_repository.delete(trigger_id, user_id=user_id)
    state_changed(user_id)


@unit_of_work
async def update_extras(user_id: str, task_id: str, changes: TaskExtrasUpdate) -> None:
    """Change what only GAIA sets on a task: its flags, its parent and its last day."""
    task = await _lock(user_id, task_id)
    if changes.parent_id is not None and changes.parent_id != task.parent_id:
        if changes.parent_id == task_id:
            raise rule_broken("A task can't be its own subtask")
        if task.completed_at is not None:
            raise rule_broken("A finished task can't become a subtask")
        if await task_repository.list_children(user_id, task_id):
            raise rule_broken("A task with subtasks can't become one")
        await _require_parent(user_id, changes.parent_id)
    await task_repository.update(
        task_id,
        user_id=user_id,
        update=TaskUpdate.model_validate(changes.model_dump(exclude_unset=True)),
    )
    state_changed(user_id)


@unit_of_work
async def build_on(user_id: str, task_id: str, related_ids: Sequence[str]) -> None:
    """Link a task to earlier ones whose lessons its runs read."""
    await _lock(user_id, task_id)
    await refuse_unknown_tasks(user_id, related_ids, itself=task_id)
    await task_repository.add_links(user_id, task_id, related_ids)


async def refuse_unknown_tasks(
    user_id: str, task_ids: Sequence[str], *, itself: str | None = None
) -> None:
    """Refuse ids that are no task of the user's, or the task they are being linked to."""
    known = await task_repository.titles(user_id, task_ids)
    if unknown := [each for each in task_ids if each not in known or each == itself]:
        raise rule_broken(f"No other task has the id {', '.join(unknown)}")


@unit_of_work
async def wait_until(user_id: str, task_id: str, step: NextStep) -> None:
    """Say what one of GAIA's tasks waits for, and move its next look to step's time."""
    task = await _lock(user_id, task_id)
    if task.assignee is not TaskAssignee.GAIA:
        raise rule_broken("Only a task GAIA does can wait for something")
    if not task.is_live:
        raise rule_broken("A task that is done or paused waits for nothing")
    await task_repository.update(
        task_id,
        user_id=user_id,
        update=TaskUpdate(waiting_on=step.waiting_on, waiting_for=step.waiting_for),
    )
    triggers = (await task_trigger_repository.for_tasks(user_id, [task_id])).get(task_id, [])
    await look_at(task, step.check_at, triggers)
    state_changed(user_id)


@unit_of_work
async def add_checklist_item(user_id: str, task_id: str, title: str) -> None:
    """Add a line to the end of a task's checklist."""
    task = await _lock(user_id, task_id)
    if len(await task_repository.checklist(task.id)) >= TASK_CHECKLIST_MAX:
        raise rule_broken(f"A checklist can have {TASK_CHECKLIST_MAX} lines at most")
    await task_repository.add_checklist_items(
        task.id, [ChecklistItem(id=new_object_id(), title=title)]
    )
    state_changed(user_id)


@unit_of_work
async def edit_checklist_item(
    user_id: str, task_id: str, item_id: str, request: ChecklistItemUpdateRequest
) -> None:
    """Rename, tick or move one line."""
    task = await _lock(user_id, task_id)
    if not await task_repository.edit_checklist_item(
        task.id,
        item_id,
        title=request.title,
        completed=request.completed,
        position=request.position,
    ):
        raise rule_broken("That line isn't on this checklist")
    state_changed(user_id)


@unit_of_work
async def remove_checklist_item(user_id: str, task_id: str, item_id: str) -> None:
    """Take a line off a task's checklist."""
    task = await _lock(user_id, task_id)
    if not await task_repository.remove_checklist_item(task.id, item_id):
        raise rule_broken("That line isn't on this checklist")
    state_changed(user_id)


# ---- what an edit means ----


async def _lock(user_id: str, task_id: str) -> TaskDocument:
    """Take the task for this edit; another edit of it waits, then sees what this one left."""
    task = await task_repository.lock(task_id, user_id=user_id)
    if task is None:
        raise task_not_found(task_id)
    return task


def _weeks_of(trigger: ScheduleTriggerInput, zone: str, now: datetime) -> EveryWeeks | None:
    """Return the weeks a schedule counts, from the one it first comes in; None when it is every week."""
    if trigger.every_weeks == 1:
        return None
    first = trigger.weeks_from
    if first is None:
        clock = Timezone.parse_strict(zone).tzinfo
        first = next_time(trigger.cron, zone, now).astimezone(clock).date()
    return EveryWeeks(trigger.every_weeks, monday_of(first))


def _next_time_after_today(triggers: list[TaskTriggerDocument], timezone: str) -> datetime | None:
    """Return when a repeating to-do ticked today comes round again, or None after its last time.

    Ticking early covers today's too.
    """
    tomorrow = start_of(user_today(timezone) + timedelta(days=1), timezone)
    left = [_time_left_at(trigger, timezone, tomorrow) for trigger in triggers]
    return min((at for at in left if at is not None), default=None)


def _time_left_at(trigger: TaskTriggerDocument, timezone: str, start: datetime) -> datetime | None:
    """Return a schedule's first time from start on, or None when its last one comes before that."""
    if trigger.cron is None or trigger.status is TriggerStatus.ENDED:
        return None
    zone = trigger.timezone or timezone
    # A cron names whole minutes, and the time looked for may be start itself.
    at = next_time(trigger.cron, zone, start - timedelta(minutes=1), trigger.weeks)
    if trigger.expires_at is not None and at >= trigger.expires_at:
        return None
    is_due_before = trigger.next_fire_at is not None and trigger.next_fire_at < start
    fires = trigger.fire_count + is_due_before
    return None if trigger.max_fires is not None and fires >= trigger.max_fires else at


async def _switches(
    task: TaskDocument,
    triggers: list[TaskTriggerDocument],
    request: TaskUpdateRequest,
    timezone: str,
) -> dict[str, object]:
    """Return what ticking for the day, opening again or switching off changes, and stop or restart its clocks."""
    changes: dict[str, object] = {}
    now = datetime.now(UTC)
    if request.is_done:
        again_at = _next_time_after_today(triggers, timezone)
        if task.assignee is TaskAssignee.USER and again_at is not None:
            # A repeating to-do is ticked for the day; its schedule goes on.
            await tell_followers(task.user_id, task.id, new_object_id(), now)
            count(
                task.user_id,
                TaskFinished(assignee="user", by="user"),
            )
            return {"last_done_at": now, "done_until": again_at}
    elif request.is_done is False:
        changes = {
            "completed_at": None,
            "completed_by": None,
            "last_done_at": None,
            "done_until": None,
        }
    if request.is_paused is not None:
        changes |= {"paused_at": now if request.is_paused else None, "pause_reason": None}
    if not changes:
        return changes
    is_live = task.model_copy(update=changes).is_live
    if not is_live:
        await stop(task)
    elif not task.is_live:
        await start_again(task, timezone, now)
    return changes


def _handover(assignee: TaskAssignee) -> dict[str, object]:
    """Return what the other owner's task cannot keep when a task changes hands."""
    if assignee is TaskAssignee.GAIA:
        return {"is_reminder": False, "suggestion": None, "last_done_at": None, "done_until": None}
    return {
        "waiting_on": None,
        "waiting_for": None,
        "reads_only_from_apps": False,
        "icon": None,
    }


async def _drop_gaia_waits(user_id: str, task_id: str) -> None:
    """Remove what GAIA was waiting for; the user's own When stays."""
    for trigger in (await task_trigger_repository.for_tasks(user_id, [task_id])).get(task_id, []):
        if trigger.set_by is TriggerSetter.GAIA:
            await task_trigger_repository.delete(trigger.id, user_id=user_id)


def _hold_the_rules(task: TaskDocument | TaskCreateRequest, kinds: Collection[TriggerKind]) -> None:
    """Refuse in words what a row could not hold, and what needs the task and its triggers together."""
    if task.is_reminder and task.assignee is TaskAssignee.GAIA:
        raise rule_broken("Only your own task can be a reminder")
    due = task.due if isinstance(task, TaskCreateRequest) else task.due_on
    if task.is_reminder and due is None and not kinds:
        raise rule_broken("A reminder needs a time")
    if task.assignee is TaskAssignee.USER and set(kinds) - {TriggerKind.SCHEDULE}:
        raise rule_broken("Your own task can repeat; anything else needs GAIA to do it")
    if task.assignee is TaskAssignee.USER and (task.icon or task.reads_only_from_apps):
        raise rule_broken("Icons and read-only are for GAIA's tasks")


# ---- building rows ----


class _Due(TypedDict):
    due_on: date | None
    due_time: time | None
    due_timezone: str | None


def _due_columns(due: DueInput | None, timezone: str) -> _Due:
    if due is None:
        return {"due_on": None, "due_time": None, "due_timezone": None}
    return {"due_on": due.on, "due_time": due.time, "due_timezone": due.timezone or timezone}


def _trigger_columns(
    trigger: TriggerInput,
    timezone: str,
    now: datetime,
    *,
    is_live: bool,
    agreed: Agreed | None = None,
) -> dict[str, object]:
    """Return a trigger's own columns, on the scheduler's list only while its task is live."""
    columns: dict[str, object] = {"max_fires": trigger.max_fires, "expires_at": trigger.expires_at}
    match trigger:
        case AtTriggerInput():
            if trigger.run_at <= now:
                raise rule_broken("That time has already passed")
            return columns | {
                "run_at": trigger.run_at,
                "next_fire_at": trigger.run_at if is_live else None,
            }
        case ScheduleTriggerInput():
            zone = trigger.timezone or timezone
            weeks = _weeks_of(trigger, zone, now)
            begins = now
            if trigger.weeks_from is not None:
                begins = max(now, start_of(trigger.weeks_from, zone) - timedelta(minutes=1))
            due = next_time(trigger.cron, zone, begins, weeks)
            return columns | {
                "cron": trigger.cron,
                "timezone": trigger.timezone,
                "every_weeks": trigger.every_weeks,
                "weeks_from": weeks.since if weeks is not None else None,
                "next_fire_at": due if is_live else None,
            }
        case FollowTriggerInput():
            return columns | {"after_task_id": trigger.after_task_id}
        case WebhookTriggerInput():
            return columns
        case WatchTriggerInput():
            return columns | {
                "next_fire_at": _first_look(trigger, now, agreed) if is_live else None,
                "max_fires": trigger.max_fires or (None if _goes_on(trigger) else 1),
            }
        case EventTriggerInput():
            if not isinstance(agreed, Listening):
                raise RuntimeError("an event trigger was stored before its app was asked")
            return columns | {
                "trigger_name": trigger.trigger_name,
                "integration_id": agreed.integration_id,
                "account_id": trigger.account_id,
                "config": trigger.config,
                "resolution": agreed.resolution,
                "conditions": agreed.conditions,
                "match": trigger.match,
                "action": trigger.action,
                "cooldown_seconds": trigger.cooldown_seconds,
                "repeat_cooldown": trigger.repeat_cooldown,
                "gate": AuthoredGate(condition=trigger.only_if, author=GateAuthor.USER)
                if trigger.only_if
                else None,
            }


def _first_look(trigger: WatchTriggerInput, now: datetime, agreed: Agreed | None) -> datetime:
    """Return when a watch first looks: at a reply's deadline, at once when it is so already, else at its next check."""
    if trigger.template is WatchTemplate.REPLY_BY and trigger.condition.reply_by is not None:
        return trigger.condition.reply_by
    if isinstance(agreed, Watching) and agreed.is_due_now:
        return now
    return now + timedelta(minutes=trigger.every_minutes)


def _goes_on(trigger: WatchTriggerInput) -> bool:
    """Whether a watch goes on once it has told something.

    A list has more to come, a site goes down again, and a status followed change by change has a
    next one. A search is for one event, so its first sure report is what was waited for.
    """
    if trigger.template is WatchTemplate.NEW_ITEMS:
        return trigger.source.query is None
    is_followed = trigger.template is WatchTemplate.STATE and trigger.condition.target is None
    return is_followed or trigger.template is WatchTemplate.UPTIME


@unit_of_work
async def _insert_trigger(
    task: TaskDocument,
    trigger: TriggerInput,
    timezone: str,
    now: datetime,
    agreed: Agreed | None = None,
    *,
    set_by: TriggerSetter = TriggerSetter.USER,
) -> TaskTriggerDocument:
    await _refuse_loop(task.user_id, task.id, trigger)
    stored = await task_trigger_repository.create(
        TaskTriggerDocument.model_validate(
            {
                "id": new_object_id(),
                "user_id": task.user_id,
                "task_id": task.id,
                "kind": trigger.kind,
                "set_by": set_by,
                # Its own instant, not the transaction's: triggers made together keep their order.
                "created_at": datetime.now(UTC),
                "provider_trigger_ids": agreed.provider_trigger_ids
                if isinstance(agreed, Listening)
                else [],
                **_trigger_columns(trigger, timezone, now, is_live=task.is_live, agreed=agreed),
            }
        )
    )
    if isinstance(trigger, WebhookTriggerInput):
        await _give_link(stored, trigger)
    if isinstance(agreed, Watching):
        await task_trigger_repository.add_watch(stored.id, agreed.watch, agreed.noted)
    return stored


@unit_of_work
async def _give_link(stored: TaskTriggerDocument, trigger: WebhookTriggerInput) -> None:
    """Give a webhook trigger a link nobody can guess, and keep its secret encrypted."""
    await task_trigger_repository.add_webhook(
        stored.id,
        path_token=secrets.token_urlsafe(),
        signing=trigger.signing,
        secret=await _sealed_secret(trigger),
    )


@unit_of_work
async def _change_signing(stored: TaskTriggerDocument, trigger: WebhookTriggerInput) -> None:
    """Check a link's requests another way, the link itself staying: Stripe signs only for one it has."""
    is_same = stored.webhook is not None and stored.webhook.signing is trigger.signing
    if is_same and trigger.secret is None:
        return
    await task_trigger_repository.set_signing(
        stored.id, signing=trigger.signing, secret=await _sealed_secret(trigger)
    )


async def _sealed_secret(trigger: WebhookTriggerInput) -> str | None:
    """Return a webhook's secret encrypted, or refuse one that doesn't fit how it is signed."""
    is_signed = trigger.signing is not WebhookSigning.NONE
    if is_signed and trigger.secret is None:
        raise rule_broken("Add the secret the other service signs with")
    if not is_signed and trigger.secret is not None:
        raise rule_broken("Choose how the secret is used, or leave it out")
    return await seal(trigger.secret) if trigger.secret is not None else None


async def _refuse_loop(user_id: str, task_id: str, trigger: TriggerInput) -> None:
    """Refuse to follow a task that isn't there, itself, or one that already follows this one."""
    if not isinstance(trigger, FollowTriggerInput):
        return
    await require_task(user_id, trigger.after_task_id)
    if trigger.after_task_id == task_id or await task_trigger_repository.leads_back(
        user_id, task_id, trigger.after_task_id
    ):
        raise rule_broken("These tasks would wait for each other forever")


async def _require_trigger(
    user_id: str, task_id: str, trigger_id: str, by: TriggerSetter = TriggerSetter.USER
) -> TaskTriggerDocument:
    trigger = await task_trigger_repository.get(trigger_id, user_id=user_id)
    if trigger is None or trigger.task_id != task_id:
        raise rule_broken("That trigger isn't on this task")
    if trigger.set_by is TriggerSetter.GAIA and by is not TriggerSetter.GAIA:
        raise rule_broken("GAIA set this one to finish its work")
    return trigger


async def _require_parent(user_id: str, parent_id: str) -> None:
    parent = await task_repository.lock(parent_id, user_id=user_id)
    if parent is None:
        raise task_not_found(parent_id)
    if parent.completed_at is not None:
        raise rule_broken("A finished task can't get new subtasks")
    if parent.parent_id is not None:
        raise rule_broken("A subtask can't have subtasks of its own")


async def _require_apps(user_id: str, app_ids: list[str]) -> None:
    usable = await integration_repository.usable_ids(user_id, app_ids)
    unknown = [app_id for app_id in app_ids if app_id not in usable]
    if unknown:
        raise rule_broken(f"No app called {unknown[0]}")
