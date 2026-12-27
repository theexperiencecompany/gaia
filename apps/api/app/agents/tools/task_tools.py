"""The task tools: everything GAIA does with the user's Tasks page, theirs and its own."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import wraps
from inspect import cleandoc
from typing import Annotated, Final, ParamSpec

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from pydantic import Field, ValidationError, WithJsonSchema

from app.agents.tools.invalid_arguments import invalid_argument_lines
from app.agents.tools.task_inputs import (
    MaybeText,
    StartInput,
    read_check,
    read_due,
    read_start,
    read_time,
)
from app.agents.tools.task_items import (
    Completion,
    Flags,
    MaybeWho,
    NewTask,
    TaskChange,
)
from app.agents.tools.task_wording import Shown, show_match, show_row, show_task
from app.agents.tools.trigger_fields import render_catalog
from app.constants.task_work import CANVAS_STANDING_RULES_SECTION, TaskCompleter, WaitingOn
from app.constants.tasks import (
    TASKS_PER_CALL_MAX,
    TaskAssignee,
    TaskDelivery,
    TaskDocumentKind,
    TaskOrigin,
    TaskState,
    TriggerSetter,
)
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.db.vector.task_vectors import search_tasks as search_task_vectors
from app.decorators import with_rate_limiting
from app.memory.user_time import resolve_user_timezone
from app.models.agent_config import AgentConfigurableView
from app.models.agent_models import current_stream_writer, get_user_id, read_agent_configurable
from app.models.short_link_models import RecordTarget, ShortLinkTargetType
from app.models.task_card_models import TaskCardAction, TaskCardData
from app.models.task_models import NextStep, TaskDocument, TaskExtras, TaskExtrasUpdate
from app.models.task_record_models import TaskRecord
from app.models.tool_card_registry import tool_card
from app.schemas.tasks import (
    AtTriggerInput,
    ChecklistItemUpdateRequest,
    TaskCreateRequest,
    TaskResponse,
    TaskUpdateRequest,
    TriggerInput,
)
from app.services.briefing.errors import refuse_a_missing_brief
from app.services.canvas_markdown import section_body
from app.services.hil.their_words import ByGaia
from app.services.links.placeholders import LINK_NOTE, link_placeholder
from app.services.links.service import attach_link
from app.services.tasks import making, reading, writing
from app.services.tasks.account_refs import owned_gmail_thread_ref
from app.services.tasks.engine.jobs import enqueue_run
from app.services.tasks.engine.starting import run_now
from app.services.tasks.errors import rule_broken
from app.services.tasks.notes import first_canvas, their_note
from app.services.tasks.record import change_rules, keep_record
from app.services.tasks.state import is_repeating
from app.services.tasks.threads import Opening, open_thread
from app.services.workflow.trigger_search import TriggerSearchService
from app.utils.errors import AppError

P = ParamSpec("P")
Answer = dict[str, object]

_WRITES: Final = "task_operations"
_LIST_MAX: Final = 50
_SEARCH_MAX: Final = 10
_EVENTS_MAX: Final = 15
_RULES_ARE_THE_USERS: Final = (
    "Standing rules hold only the user's own words, and nobody is in this run. Say what you "
    "noticed in the record"
)
States = Annotated[
    list[TaskState] | None,
    WithJsonSchema({"type": "array", "items": {"enum": [each.value for each in TaskState]}}),
]


def _why(refused: AppError | ValidationError) -> str:
    """Word a refusal for the model, ending on what it means for the task: nothing was saved."""
    if isinstance(refused, AppError):
        why = [part.removesuffix(".") for part in (refused.message, refused.fix) if part]
    else:
        why = [invalid_argument_lines(refused.errors())]
    return f"{'. '.join(why)}. Nothing was saved."


async def _by_itself(about: Answer, work: Awaitable[Answer]) -> Answer:
    """Do one task of a call on its own, so that refusing it leaves the others be."""
    try:
        return await work
    except (AppError, ValidationError) as refused:
        return {**about, "error": _why(refused)}


def _refuse_too_many(count: int) -> None:
    if count > TASKS_PER_CALL_MAX:
        raise rule_broken(
            f"One call takes at most {TASKS_PER_CALL_MAX} tasks; send the rest in another"
        )


def _tells_refusals(run: Callable[P, Awaitable[Answer]]) -> Callable[P, Awaitable[Answer]]:
    """Answer the model with why a request was refused, so it can put it right."""

    @wraps(run)
    async def answered(*args: P.args, **kwargs: P.kwargs) -> Answer:
        try:
            return await run(*args, **kwargs)
        except AppError as refused:
            return {"error": _why(refused)}

    # The model is sent the docstring as it stands, its indentation too.
    answered.__doc__ = cleandoc(run.__doc__ or "")
    return answered


async def _zone(user_id: str) -> str:
    return (await resolve_user_timezone(user_id)).value


async def _show(user_id: str, action: TaskCardAction, task_ids: list[str]) -> None:
    """Show the tasks' card in the chat, as they stand now."""
    tasks = [
        task
        for task_id in task_ids
        if (task := await task_repository.get(task_id, user_id=user_id)) is not None
    ]
    _show_rows(action, await reading.rows_of(user_id, tasks))


def _show_rows(action: TaskCardAction, rows: list[TaskResponse]) -> None:
    if rows:
        card = TaskCardData(action=action, tasks=rows)
        current_stream_writer()(tool_card("task_data", card))


async def _read_starts(
    user_id: str, starts: list[StartInput] | None, zone: str
) -> list[TriggerInput]:
    return [await read_start(user_id, start, zone) for start in starts or []]


def _next_step(
    check_again: str | None, waits_on: WaitingOn | None, waiting_for: str | None, zone: str
) -> NextStep | None:
    if check_again is None:
        if waits_on is not None or waiting_for is not None:
            raise rule_broken("Say when to look again too: check_again, e.g. '3d'")
        return None
    return NextStep(
        waiting_on=waits_on or WaitingOn.TIME,
        waiting_for=waiting_for,
        check_at=read_check(check_again, zone),
    )


def _refuse_for_an_outside_app(run: AgentConfigurableView) -> None:
    """Refuse an app the user connected giving GAIA work: it would go on after they cut the app off."""
    if run.connected_app_grant_id or not run.conversation_id:
        raise rule_broken(
            "A connected app can add the user's own to-dos and reminders. Work for GAIA has to be "
            "asked for in GAIA"
        )


def _refuse_invented_rules(
    run: AgentConfigurableView, part_of: str | None, notes: str | None
) -> None:
    """Refuse a subtask a background run opens with rules no user gave; its parent's bind it already."""
    is_alone = run.execution_mode == "background"
    if is_alone and part_of and section_body(notes, CANVAS_STANDING_RULES_SECTION):
        raise rule_broken(_RULES_ARE_THE_USERS)


async def _the_same_already(user_id: str, request: TaskCreateRequest) -> TaskDocument | None:
    """Return the user's open task that says just what this one would, so asking twice makes one."""
    alike = [
        task
        for task in await task_repository.list_open(user_id)
        if task.title.casefold() == request.title.casefold()
        and task.assignee is request.assignee
        and task.is_reminder == request.is_reminder
        and (task.due_on, task.due_time)
        == ((request.due.on, request.due.time) if request.due else (None, None))
    ]
    triggers = await task_trigger_repository.for_tasks(user_id, [task.id for task in alike])
    # Only a schedule can start the user's own; anything else is refused when it is made.
    repeats = {
        (getattr(trigger, "cron", None), getattr(trigger, "every_weeks", 1))
        for trigger in request.triggers
    }
    return next(
        (
            task
            for task in alike
            if {(t.cron, t.every_weeks) for t in triggers.get(task.id, [])} == repeats
        ),
        None,
    )


async def _asked_for(
    user_id: str, run: AgentConfigurableView, zone: str, new: NewTask
) -> tuple[TaskCreateRequest, NextStep | None, TaskExtras]:
    """Read what one new task says, refusing what cannot be."""
    _refuse_invented_rules(run, new.part_of, new.notes)
    is_gaias = new.who == TaskAssignee.GAIA
    if is_gaias:
        _refuse_for_an_outside_app(run)
    is_title_again = (
        new.details is not None and new.details.strip(" .").casefold() == new.title.casefold()
    )
    says_more = None if is_title_again else new.details
    done_when = new.done_when or []
    request = TaskCreateRequest(
        title=new.title,
        body=says_more if is_gaias else their_note(says_more, new.notes, done_when, new.evidence),
        assignee=TaskAssignee(new.who),
        priority=new.priority,
        parent_id=new.part_of,
        is_reminder=new.remind,
        due=read_due(new.due, zone) if new.due else None,
        triggers=await _read_starts(user_id, new.starts, zone),
        checklist=new.checklist or [],
        app_ids=new.apps or [],
        delivery=new.tells or _tells_by_default(new.part_of, new.email_thread),
        delivery_channel=new.tell_on,
        # A run that may only read cannot hand its work a wider reach than its own.
        reads_only_from_apps=is_gaias and (new.reads_only or run.apps_read_only),
    )
    step = _next_step(new.check_again, new.waits_on, new.waiting_for, zone)
    if is_gaias and step is None:
        if not (request.triggers or new.only_when_asked or new.email_thread):
            raise rule_broken(
                "A task of yours needs a next step or it is forgotten: starts, or check_again with "
                "waits_on. If only the user starts it, set only_when_asked"
            )
    if step is not None and not is_gaias:
        raise rule_broken("check_again is for a task GAIA does; for the user's own, use due")
    extras = TaskExtras(
        origin=TaskOrigin.CHAT,
        source_conversation_id=run.conversation_id,
        flags=new.flags or [],
        waiting_on=step.waiting_on if step else None,
        waiting_for=step.waiting_for if step else None,
        expires_at=read_time(new.worth_until, "worth_until", zone) if new.worth_until else None,
        notes={TaskDocumentKind.CANVAS: first_canvas(new.title, new.notes, done_when, new.evidence)}
        if is_gaias
        else {},
    )
    await refuse_a_missing_brief(user_id, request.delivery)
    return request, step, extras


async def _make_or_find(
    user_id: str,
    zone: str,
    new: NewTask,
    asked: tuple[TaskCreateRequest, NextStep | None, TaskExtras],
) -> tuple[TaskDocument, str]:
    """Make the task, or return the one they already have, with what to say of it."""
    request, step, extras = asked
    if new.email_thread is not None:
        ref = await owned_gmail_thread_ref(user_id, new.email_thread, new.email_account)
        if isinstance(ref, str):
            raise rule_broken(ref)
        opened = await open_thread(user_id, ref, request, zone, Opening(extras, step))
        return opened.task, _about_thread(was_open=opened.was_open, came_back=opened.came_back)
    is_theirs = request.assignee is TaskAssignee.USER
    if is_theirs and (same := await _the_same_already(user_id, request)) is not None:
        said = "They already have this one; nothing was added."
        if request.body and (same.body is None or request.body not in same.body):
            said += " Its note was not kept: add it to its details with update_tasks."
        return same, said
    looks = [AtTriggerInput(run_at=step.check_at)] if step else []
    return await making.make_task(user_id, request, zone, extras, looks), "Created."


async def _create(
    user_id: str, run: AgentConfigurableView, zone: str, new: NewTask, shown_ids: list[str]
) -> Answer:
    asked = await _asked_for(user_id, run, zone, new)
    # Checked before the task exists: linking comes after it, and may not leave a half-made one.
    if new.builds_on:
        await writing.refuse_unknown_tasks(user_id, new.builds_on)
    task, said = await _make_or_find(user_id, zone, new, asked)
    if new.builds_on:
        await writing.build_on(user_id, task.id, new.builds_on)
    shown_ids.append(task.id)
    return {"result": said, "task": await _shown(user_id, task.id, zone)}


@tool
@with_rate_limiting(_WRITES)
@_tells_refusals
async def create_tasks(
    config: RunnableConfig, tasks: Annotated[list[NewTask], Field(min_length=1)]
) -> Answer:
    """Put things on the user's Tasks page: to-dos, reminders, or work GAIA does for them.

    Their tasks live here unless they name another app, so never ask which. Make all of them in
    one call. One that needs another's id (part_of, builds_on, after_task_id) goes in a later call.
    - "renew my passport by Friday": who=user, due.
    - "remind me to call mum at 6", "in 20 minutes": who=user, due, remind. "Every weekday at 11":
      starts=[schedule] and remind.
    - "every Monday send me my meetings", "when a client emails, draft a reply": who=gaia, starts.
    - "tell me when this drops below 40", "when Apple announces it": who=gaia, starts=[watch] alone;
      it tells them itself, so details only for work on top.
    - "email Rahul and follow up if he goes quiet": send it, then who=gaia, email_thread,
      waits_on=event, check_again='3d'.

    For one of yours, search_tasks first and change what is there; what the user asks to
    have on their list is always new. A gaia task needs starts, check_again or
    only_when_asked. When to look and how long to wait are yours: never ask, say what you
    chose. Take on what they want watched or chased at once, with what you know (an
    event for any mail that mentions it), and only then ask_user who or which, if you could
    not find it. For other work, ask_user first when a detail that changes it is missing.
    """
    _refuse_too_many(len(tasks))
    user_id = get_user_id(config)
    run = read_agent_configurable(config)
    zone = await _zone(user_id)
    shown_ids: list[str] = []
    results = [
        await _by_itself({"title": new.title}, _create(user_id, run, zone, new, shown_ids))
        for new in tasks
    ]
    await _show(user_id, TaskCardAction.CREATED, list(dict.fromkeys(shown_ids)))
    return {"results": results}


def _tells_by_default(part_of: str | None, email_thread: str | None) -> TaskDelivery:
    """Return how a task reports when nobody said: a subtask to its parent, unless mail can't wait."""
    is_quiet = part_of is not None and email_thread is None
    return TaskDelivery.SILENT if is_quiet else TaskDelivery.NOW


def _about_thread(*, was_open: bool, came_back: bool) -> str:
    if was_open:
        return (
            "Nothing was made: this thread has an open task already. Change that one with "
            "update_tasks."
        )
    if came_back:
        return (
            "This thread's finished task is open again, with its history. Your notes were not "
            "written: say where it stands now with update_tasks' record."
        )
    return "Created."


async def _shown(user_id: str, task_id: str, zone: str) -> Shown:
    return show_task(await reading.get_task(user_id, task_id), zone)


@dataclass(frozen=True)
class _Edit:
    """Everything one call asks to change about a task."""

    fields: Mapping[str, object]
    #: The chat GAIA makes them in.
    by_gaia: ByGaia
    #: What only GAIA sets, which the page has no field for.
    hidden: Mapping[str, object]
    step: NextStep | None
    add_steps: Sequence[str]
    tick_steps: Sequence[str]
    remove_steps: Sequence[str]
    builds_on: Sequence[str]
    record: TaskRecord | None
    add_rule: str | None
    drop_rule: str | None


@unit_of_work
async def _apply(user_id: str, task_id: str, zone: str, edit: _Edit) -> None:
    """Make every change of an edit, or none when one is refused."""
    if edit.fields:
        await writing.update_task(
            user_id,
            task_id,
            TaskUpdateRequest.model_validate(edit.fields),
            zone,
            by_gaia=edit.by_gaia,
        )
    if edit.hidden:
        await writing.update_extras(user_id, task_id, TaskExtrasUpdate.model_validate(edit.hidden))
    if edit.step is not None:
        await writing.wait_until(user_id, task_id, edit.step)
    for line in edit.add_steps:
        await writing.add_checklist_item(user_id, task_id, line)
    for line_id in edit.tick_steps:
        await writing.edit_checklist_item(
            user_id, task_id, line_id, ChecklistItemUpdateRequest(completed=True)
        )
    for line_id in edit.remove_steps:
        await writing.remove_checklist_item(user_id, task_id, line_id)
    if edit.builds_on:
        await writing.build_on(user_id, task_id, edit.builds_on)
    if edit.add_rule or edit.drop_rule or edit.record is not None:
        await _keep_notes(await reading.require_task(user_id, task_id), zone, edit)


@unit_of_work
async def _keep_notes(task: TaskDocument, zone: str, edit: _Edit) -> None:
    if task.assignee is not TaskAssignee.GAIA:
        raise rule_broken(
            "Only a task GAIA does has notes and rules; for the user's own, use details"
        )
    now = datetime.now(UTC)
    if edit.add_rule or edit.drop_rule:
        await change_rules(task, zone, now, add=edit.add_rule, drop=edit.drop_rule)
    if edit.record is not None:
        await keep_record(task, edit.record, now)


async def _change(
    user_id: str,
    run: AgentConfigurableView,
    zone: str,
    task_id: str,
    change: TaskChange,
    shown_ids: list[str],
) -> Answer:
    if change.who == TaskAssignee.GAIA:
        _refuse_for_an_outside_app(run)
    if (change.add_rule or change.drop_rule) and run.execution_mode == "background":
        raise rule_broken(_RULES_ARE_THE_USERS)
    fields: dict[str, object] = {
        "title": change.title,
        "body": change.details,
        "assignee": change.who,
        "is_reminder": change.remind,
        "is_paused": change.paused,
        "is_done": False if change.reopen else None,
        "delivery": change.tells,
        "delivery_channel": change.tell_on,
        "app_ids": change.apps,
        "priority": change.priority,
        "reads_only_from_apps": change.reads_only,
    }
    sent = {name: value for name, value in fields.items() if value is not None}
    if change.due is not None:
        sent["due"] = read_due(change.due, zone) if change.due else None
    hidden: dict[str, object] = {
        name: value
        for name, value in {"flags": change.flags, "parent_id": change.part_of}.items()
        if value is not None
    }
    if change.worth_until is not None:
        hidden["expires_at"] = (
            read_time(change.worth_until, "worth_until", zone) if change.worth_until else None
        )
    await _apply(
        user_id,
        task_id,
        zone,
        _Edit(
            fields=sent,
            by_gaia=ByGaia(run.conversation_id),
            hidden=hidden,
            step=_next_step(change.check_again, change.waits_on, change.waiting_for, zone),
            add_steps=change.add_steps or (),
            tick_steps=change.tick_steps or (),
            remove_steps=change.remove_steps or (),
            builds_on=change.builds_on or (),
            record=change.record,
            add_rule=change.add_rule,
            drop_rule=change.drop_rule,
        ),
    )
    shown_ids.append(task_id)
    return {"task_id": task_id, "result": "Saved.", "task": await _shown(user_id, task_id, zone)}


@tool
@with_rate_limiting(_WRITES)
@_tells_refusals
async def update_tasks(
    config: RunnableConfig, changes: Annotated[list[TaskChange], Field(min_length=1)]
) -> Answer:
    """Change tasks. Only what you pass changes; when one starts is start_task_when.

    The same change to many is one entry naming them all; make every change in one call.
    """
    _refuse_too_many(sum(len(change.task_ids) for change in changes))
    user_id = get_user_id(config)
    zone = await _zone(user_id)
    run = read_agent_configurable(config)
    shown_ids: list[str] = []
    results = [
        await _by_itself(
            {"task_id": task_id}, _change(user_id, run, zone, task_id, change, shown_ids)
        )
        for change in changes
        for task_id in change.task_ids
    ]
    await _show(user_id, TaskCardAction.UPDATED, list(dict.fromkeys(shown_ids)))
    return {"results": results}


@tool
@with_rate_limiting(_WRITES)
@_tells_refusals
async def start_task_when(
    config: RunnableConfig,
    task_id: str,
    start: StartInput,
    asked_by_user: Annotated[
        bool,
        "True when the user said when it starts. False when you set it to hear of something the "
        "work is waiting for.",
    ],
) -> Answer:
    """Give a task one more thing that starts it, besides what it has.

    An app event is written as event_fields shows it. For "the next time X happens, but only until
    11", set max_times=1 and until.
    """
    user_id = get_user_id(config)
    zone = await _zone(user_id)
    await making.add_trigger(
        user_id,
        task_id,
        await read_start(user_id, start, zone),
        zone,
        TriggerSetter.USER if asked_by_user else TriggerSetter.GAIA,
    )
    await _show(user_id, TaskCardAction.UPDATED, [task_id])
    return {"result": "Saved.", "task": await _shown(user_id, task_id, zone)}


@tool
@with_rate_limiting(_WRITES)
@_tells_refusals
async def stop_starting_task(
    config: RunnableConfig,
    task_id: str,
    start_id: Annotated[str, "The id of one of its starts, as the task shows it"],
) -> Answer:
    """Take away one thing that starts a task. To change a start, take it away and add the new one."""
    user_id = get_user_id(config)
    zone = await _zone(user_id)
    await writing.remove_trigger(user_id, task_id, start_id, TriggerSetter.GAIA)
    await _show(user_id, TaskCardAction.UPDATED, [task_id])
    return {"result": "Saved.", "task": await _shown(user_id, task_id, zone)}


@unit_of_work
async def _finish(user_id: str, task: TaskDocument, zone: str, record: TaskRecord) -> None:
    """Finish a task, and keep on one of GAIA's what was achieved."""
    await writing.update_task(
        user_id, task.id, TaskUpdateRequest(is_done=True), zone, TaskCompleter.GAIA
    )
    if task.assignee is TaskAssignee.GAIA:
        await keep_record(task, record, datetime.now(UTC))


async def _complete(user_id: str, zone: str, done: Completion, shown_ids: list[str]) -> Answer:
    task_id = done.task_id
    task = await reading.require_task(user_id, task_id)
    triggers = (await task_trigger_repository.for_tasks(user_id, [task_id])).get(task_id, [])
    is_gaias = task.assignee is TaskAssignee.GAIA
    if is_gaias and is_repeating(triggers) and not done.stop_repeating:
        raise rule_broken(
            "This one repeats, and one finished run doesn't end it: leave it. If the user asked to "
            "stop it for good, set stop_repeating"
        )
    await _finish(
        user_id, task, zone, TaskRecord(log=f"Finished: {done.outcome}", learned=done.learned)
    )
    shown_ids.append(task_id)
    if not is_gaias:
        return {"task_id": task_id, "result": "Ticked."}
    target = RecordTarget(type=ShortLinkTargetType.TODO_DELIVERABLE, id=task_id)
    if await attach_link(user_id, target) is None:
        return {"task_id": task_id, "result": "Finished."}
    return {
        "task_id": task_id,
        "result": f"Finished. {LINK_NOTE} Link to the result: {link_placeholder(target)}",
    }


@tool
@with_rate_limiting(_WRITES)
@_tells_refusals
async def complete_tasks(
    config: RunnableConfig, tasks: Annotated[list[Completion], Field(min_length=1)]
) -> Answer:
    """Finish tasks and their subtasks as soon as their goal is met; do not wait to be told.

    Finish all of them in one call. The user's own repeating to-do is ticked for today only. A run
    of a task finishes it with its record's done instead.
    """
    _refuse_too_many(len(tasks))
    user_id = get_user_id(config)
    zone = await _zone(user_id)
    shown_ids: list[str] = []
    results = [
        await _by_itself({"task_id": done.task_id}, _complete(user_id, zone, done, shown_ids))
        for done in tasks
    ]
    await _show(user_id, TaskCardAction.FINISHED, list(dict.fromkeys(shown_ids)))
    return {"results": results}


@tool
@with_rate_limiting(_WRITES)
@_tells_refusals
async def delete_tasks(
    config: RunnableConfig,
    task_ids: Annotated[list[str], "Every task to delete; each goes with its subtasks and history"],
) -> Answer:
    """Delete tasks for good. Only when the user asks for it to be gone; done is complete_tasks."""
    user_id = get_user_id(config)
    tasks = [await reading.require_task(user_id, task_id) for task_id in task_ids]
    rows = await reading.rows_of(user_id, tasks)
    for task in tasks:
        await writing.delete_task(user_id, task.id)
    _show_rows(TaskCardAction.DELETED, rows)
    return {"result": f"Deleted: {', '.join(task.title for task in tasks)}"}


@tool
@with_rate_limiting(_WRITES)
@_tells_refusals
async def run_task(config: RunnableConfig, task_id: str) -> Answer:
    """Start one of GAIA's tasks now, on its own; its result reaches the user when it is done."""
    user_id = get_user_id(config)
    run = await run_now(user_id, task_id, datetime.now(UTC))
    await enqueue_run(run.id)
    await _show(user_id, TaskCardAction.STARTED, [task_id])
    return {"result": "Started. It tells the user itself; do not wait for it."}


@tool
@_tells_refusals
async def list_tasks(
    config: RunnableConfig,
    who: MaybeWho = None,
    states: Annotated[States, "standing: repeats or listens. scheduled: once, later"] = None,
    due_by: Annotated[MaybeText, "'2026-10-02'"] = None,
    needs_user: Annotated[bool, "Only those stuck until the user does something"] = False,
    part_of: MaybeText = None,
    email_thread: MaybeText = None,
    flags: Flags = None,
    title_has: MaybeText = None,
) -> Answer:
    """List the Tasks page, the user's and GAIA's: open ones and those finished today.

    Every filter narrows it; states=['done'] adds all finished ones. For "what are my todos",
    "what's due this week". To find one by what it was about, search_tasks.
    """
    user_id = get_user_id(config)
    zone = await _zone(user_id)
    page = await reading.list_tasks(
        user_id,
        zone,
        search=title_has,
        include_done=TaskState.DONE in (states or []) or email_thread is not None,
    )
    last_day = read_due(due_by, zone).on if due_by else None
    about = (
        None
        if email_thread is None
        else {task.id for task in await task_repository.about_thread(user_id, email_thread)}
    )
    rows = [
        task
        for task in page.tasks
        if (who is None or task.assignee == who)
        and (not states or task.state in states)
        and (last_day is None or (task.due_on is not None and task.due_on <= last_day))
        and (not needs_user or task.needs is not None)
        and (part_of is None or task.parent_id == part_of)
        and (about is None or task.id in about)
        and set(flags or []) <= set(task.flags)
    ]
    _show_rows(TaskCardAction.LISTED, rows[:_LIST_MAX])
    return {
        "total": len(rows),
        "tasks": [show_row(row, zone) for row in rows[:_LIST_MAX]],
        **({"note": f"Only the first {_LIST_MAX}; narrow it"} if len(rows) > _LIST_MAX else {}),
    }


@tool
@_tells_refusals
async def get_task(config: RunnableConfig, task_id: str) -> Answer:
    """Read one task: its details, checklist, subtasks, starts and last run. Its notes are files."""
    user_id = get_user_id(config)
    zone = await _zone(user_id)
    return {"task": await _shown(user_id, task_id, zone)}


@tool
@_tells_refusals
async def search_tasks(
    config: RunnableConfig,
    query: Annotated[str, "What it was about, in a few words"],
    include_done: bool = True,
) -> Answer:
    """Find tasks by what they are about, finished ones and GAIA's notes included.

    Before making a task, and for "what happened with Rahul's contract?".
    """
    found = await search_task_vectors(
        get_user_id(config), query, limit=_SEARCH_MAX, include_done=include_done
    )
    return {"tasks": [show_match(match) for match in found]}


@tool
@_tells_refusals
async def find_events(
    config: RunnableConfig,
    query: Annotated[str, "What should start the task: 'a new Slack message'"],
) -> Answer:
    """Find the app events that can start a task, and whether each app is connected."""
    found = await TriggerSearchService.search(
        query=query, user_id=get_user_id(config), limit=_EVENTS_MAX
    )
    return {"events": [event.model_dump(mode="json") for event in found]}


@tool
async def event_fields(event: Annotated[str, "The event's slug, e.g. 'gmail_new_message'"]) -> str:
    """Show what one app event carries, the tests its fields take and what to narrow it to.

    An unknown slug lists every event.
    """
    return render_catalog(event)


tools = [
    create_tasks,
    update_tasks,
    start_task_when,
    stop_starting_task,
    complete_tasks,
    delete_tasks,
    run_task,
    list_tasks,
    get_task,
    search_tasks,
    find_events,
    event_fields,
]
