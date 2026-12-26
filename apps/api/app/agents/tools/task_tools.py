"""The task tools: everything GAIA does with the user's Tasks page, theirs and its own."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import wraps
from typing import Annotated, Final, Literal, ParamSpec

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from pydantic import WithJsonSchema

from app.agents.tools.task_inputs import (
    ClearableText,
    MaybeText,
    MaybeTexts,
    StartInput,
    Starts,
    read_check,
    read_due,
    read_start,
    read_time,
    words_of,
)
from app.agents.tools.task_wording import Shown, show_match, show_row, show_task
from app.agents.tools.trigger_fields import render_catalog
from app.constants.notifications import NotificationChannel
from app.constants.task_work import CANVAS_STANDING_RULES_SECTION, TaskCompleter, WaitingOn
from app.constants.tasks import (
    Priority,
    TaskAssignee,
    TaskDelivery,
    TaskDocumentKind,
    TaskFlag,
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
#: Who a task is for, as the tools say it.
Who = Literal["user", "gaia"]
CheckAgain = Annotated[
    MaybeText,
    "When GAIA looks at it again if nothing wakes it sooner: '4h', '3d', '1w' or ISO, two weeks at "
    "most. A time the user gave is a start instead",
]
WaitsOn = Annotated[
    WaitingOn | None,
    words_of(WaitingOn),
    "With check_again: event (a reply or change starts it), time, sub_todos, or unplanned (no plan "
    "yet)",
]
WaitingFor = Annotated[
    MaybeText, "With check_again, as the user reads it: 'Rahul to reply about the contract'"
]
Tells = Annotated[TaskDelivery | None, words_of(TaskDelivery)]
TellOn = Annotated[
    NotificationChannel | None,
    words_of(NotificationChannel),
    "Only when they named the app, or mobile: their phone",
]
MaybeWho = Annotated[Who | None, WithJsonSchema({"type": "string", "enum": ["user", "gaia"]})]
States = Annotated[
    list[TaskState] | None,
    WithJsonSchema({"type": "array", "items": {"enum": [each.value for each in TaskState]}}),
]
Flags = Annotated[
    list[TaskFlag] | None,
    WithJsonSchema({"type": "array", "items": {"enum": [each.value for each in TaskFlag]}}),
]


def _tells_refusals(run: Callable[P, Awaitable[Answer]]) -> Callable[P, Awaitable[Answer]]:
    """Answer the model with why a request was refused, so it can put it right."""

    @wraps(run)
    async def answered(*args: P.args, **kwargs: P.kwargs) -> Answer:
        try:
            return await run(*args, **kwargs)
        except AppError as refused:
            why = [part.removesuffix(".") for part in (refused.message, refused.fix) if part]
            return {"error": f"{'. '.join(why)}. Nothing was saved."}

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


@tool
@with_rate_limiting(_WRITES)
@_tells_refusals
async def create_task(
    config: RunnableConfig,
    title: Annotated[str, "Short and plain: 'Call the dentist'. Never its date, time or priority"],
    who: Annotated[
        Who, "user: something they do themselves. gaia: something GAIA does, now or later"
    ],
    details: Annotated[
        MaybeText,
        "For gaia: what to do each time, complete enough to work from alone, with the fields, format "
        "and time window they asked for. For user: only what they said beyond title and date",
    ] = None,
    due: Annotated[
        MaybeText,
        "The day, '2026-10-02', or with a time, '2026-10-02T17:00', on the user's clock; or '2h' "
        "from now",
    ] = None,
    remind: Annotated[
        bool, "For user: ring at the due time, or each time it repeats. For every 'remind me'"
    ] = False,
    starts: Starts = None,
    check_again: CheckAgain = None,
    waits_on: WaitsOn = None,
    waiting_for: WaitingFor = None,
    only_when_asked: Annotated[bool, "For gaia: only the user starts it"] = False,
    tells: Annotated[
        Tells,
        "How the user hears of each result: now, brief (their next daily brief) or silent. Only "
        "from what they said",
    ] = None,
    tell_on: TellOn = None,
    apps: Annotated[
        MaybeTexts,
        "Ids of the apps it needs, ['gmail']. It waits for one not connected yet: offer to connect it",
    ] = None,
    priority: Annotated[Priority, words_of(Priority), "Only when they said"] = Priority.NONE,
    checklist: Annotated[MaybeTexts, "Its steps, when they gave some"] = None,
    part_of: Annotated[
        MaybeText, "Id of the task it is a piece of, which hears its results and ends it"
    ] = None,
    builds_on: Annotated[MaybeTexts, "Ids of earlier tasks whose lessons it should read"] = None,
    done_when: Annotated[
        MaybeTexts,
        "For gaia: what must be true for it to be done: 'the feature is live for users'",
    ] = None,
    evidence: Annotated[
        MaybeText, "Where proof of that shows up: an app, a thread, a page, the user's word"
    ] = None,
    notes: Annotated[
        MaybeText,
        "On the user's own too: a note they asked to keep on it, or what to remember already (ids, state)",
    ] = None,
    email_thread: Annotated[
        MaybeText,
        "The Gmail thread id when it is about one: it starts on every message there. A second task "
        "for a thread returns its first",
    ] = None,
    email_account: Annotated[MaybeText, "The thread's Gmail account, if they have several"] = None,
    flags: Annotated[Flags, "What the thread asks for or waits on"] = None,
    worth_until: Annotated[MaybeText, "When it stops mattering, done or not: ISO or '2w'"] = None,
    reads_only: Annotated[bool, "For gaia: it may change nothing in the user's apps"] = False,
) -> Answer:
    """Put something on the user's Tasks page: a to-do, a reminder, or work GAIA does for them.

    It is where their tasks live unless they name another app, so never ask which one to use.
    - "add milk to my list", "renew my passport by Friday": who=user, due.
    - "remind me to call mum at 6", "in 20 minutes": who=user, due, remind. "Every weekday at 11":
      starts=[schedule] and remind.
    - "every Monday send me my meetings", "when a client emails, draft a reply": who=gaia, starts.
    - "tell me when this drops below 40", "when Apple announces it": who=gaia, starts=[watch] alone;
      it tells them by itself, so details only for work on top of that.
    - "email Rahul and follow up if he goes quiet": send it, then who=gaia, email_thread,
      waits_on=event, check_again='3d'.

    For one of yours, search_tasks first and change the one there is; what the user asks to
    have on their list is always a new one. A gaia task needs starts, check_again or
    only_when_asked. When to look and how long to wait are yours to choose: never ask, say
    what you chose. Take on what they want watched or chased at once, with what you know (an
    event for any mail that mentions it), and only then ask_user who or which, if you could
    not find it. For other work, ask_user first when a detail that changes it is missing.
    """
    user_id = get_user_id(config)
    run = read_agent_configurable(config)
    zone = await _zone(user_id)
    _refuse_invented_rules(run, part_of, notes)
    is_gaias = who == TaskAssignee.GAIA
    if is_gaias:
        _refuse_for_an_outside_app(run)
    is_title_again = details is not None and details.strip(" .").casefold() == title.casefold()
    says_more = None if is_title_again else details
    request = TaskCreateRequest(
        title=title,
        body=says_more if is_gaias else their_note(says_more, notes, done_when or [], evidence),
        assignee=TaskAssignee(who),
        priority=priority,
        parent_id=part_of,
        is_reminder=remind,
        due=read_due(due, zone) if due else None,
        triggers=await _read_starts(user_id, starts, zone),
        checklist=checklist or [],
        app_ids=apps or [],
        delivery=tells or _tells_by_default(part_of, email_thread),
        delivery_channel=tell_on,
        # A run that may only read cannot hand its work a wider reach than its own.
        reads_only_from_apps=is_gaias and (reads_only or run.apps_read_only),
    )
    step = _next_step(check_again, waits_on, waiting_for, zone)
    if is_gaias and step is None and not (request.triggers or only_when_asked or email_thread):
        raise rule_broken(
            "A task of yours needs a next step or it is forgotten: starts, or check_again with "
            "waits_on. If only the user starts it, set only_when_asked"
        )
    if step is not None and not is_gaias:
        raise rule_broken("check_again is for a task GAIA does; for the user's own, use due")
    extras = TaskExtras(
        origin=TaskOrigin.CHAT,
        source_conversation_id=run.conversation_id,
        flags=flags or [],
        waiting_on=step.waiting_on if step else None,
        waiting_for=step.waiting_for if step else None,
        expires_at=read_time(worth_until, "worth_until", zone) if worth_until else None,
        notes={TaskDocumentKind.CANVAS: first_canvas(title, notes, done_when or [], evidence)}
        if is_gaias
        else {},
    )
    await refuse_a_missing_brief(user_id, request.delivery)
    if email_thread is not None:
        ref = await owned_gmail_thread_ref(user_id, email_thread, email_account)
        if isinstance(ref, str):
            raise rule_broken(ref)
        opened = await open_thread(user_id, ref, request, zone, Opening(extras, step))
        task, said = (
            opened.task,
            _about_thread(was_open=opened.was_open, came_back=opened.came_back),
        )
    elif not is_gaias and (same := await _the_same_already(user_id, request)) is not None:
        task, said = same, "They already have this one; nothing was added."
        if request.body and (same.body is None or request.body not in same.body):
            said += " Its note was not kept: add it to its details with update_task."
    else:
        looks = [AtTriggerInput(run_at=step.check_at)] if step else []
        task, said = await making.make_task(user_id, request, zone, extras, looks), "Created."
    if builds_on:
        await writing.build_on(user_id, task.id, builds_on)
    await _show(user_id, TaskCardAction.CREATED, [task.id])
    return {"result": said, "task": await _shown(user_id, task.id, zone)}


def _tells_by_default(part_of: str | None, email_thread: str | None) -> TaskDelivery:
    """Return how a task reports when nobody said: a subtask to its parent, unless mail can't wait."""
    is_quiet = part_of is not None and email_thread is None
    return TaskDelivery.SILENT if is_quiet else TaskDelivery.NOW


def _about_thread(*, was_open: bool, came_back: bool) -> str:
    if was_open:
        return (
            "Nothing was made: this thread has an open task already. Change that one with "
            "update_task."
        )
    if came_back:
        return (
            "This thread's finished task is open again, with its history. Your notes were not "
            "written: say where it stands now with update_task's record."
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


@tool
@with_rate_limiting(_WRITES)
@_tells_refusals
async def update_task(
    config: RunnableConfig,
    task_id: str,
    title: MaybeText = None,
    details: Annotated[ClearableText, "Replaces it; '' clears it"] = None,
    who: Annotated[MaybeWho, "Hand it over"] = None,
    due: Annotated[ClearableText, "As in create_task; '' clears it"] = None,
    remind: bool | None = None,
    check_again: CheckAgain = None,
    waits_on: WaitsOn = None,
    waiting_for: WaitingFor = None,
    paused: Annotated[bool | None, "Off until set back to false"] = None,
    reopen: bool = False,
    tells: Annotated[Tells, "Only when they ask to hear of it another way"] = None,
    tell_on: TellOn = None,
    apps: Annotated[MaybeTexts, "Replaces them all"] = None,
    priority: Annotated[Priority | None, words_of(Priority)] = None,
    add_steps: Annotated[MaybeTexts, "Checklist lines"] = None,
    tick_steps: Annotated[MaybeTexts, "Ids of checklist lines"] = None,
    remove_steps: Annotated[MaybeTexts, "Ids of checklist lines"] = None,
    part_of: Annotated[MaybeText, "Id of its new parent"] = None,
    builds_on: Annotated[MaybeTexts, "Ids of earlier tasks to add"] = None,
    flags: Annotated[Flags, "Replaces them all"] = None,
    worth_until: Annotated[ClearableText, "When it stops mattering; '' clears it"] = None,
    reads_only: bool | None = None,
    record: Annotated[
        TaskRecord | None, "For a task of GAIA's; its own run gives one in finish_task"
    ] = None,
    add_rule: Annotated[
        MaybeText,
        "A new Standing rule: how the user wants it to behave from now on, in their words",
    ] = None,
    drop_rule: Annotated[
        MaybeText, "Words of the one Standing rule the user took back, or that add_rule replaces"
    ] = None,
) -> Answer:
    """Change a task. Only what you pass changes; when it starts is start_task_when."""
    user_id = get_user_id(config)
    zone = await _zone(user_id)
    run = read_agent_configurable(config)
    if who == TaskAssignee.GAIA:
        _refuse_for_an_outside_app(run)
    if (add_rule or drop_rule) and run.execution_mode == "background":
        raise rule_broken(_RULES_ARE_THE_USERS)
    fields: dict[str, object] = {
        "title": title,
        "body": details,
        "assignee": who,
        "is_reminder": remind,
        "is_paused": paused,
        "is_done": False if reopen else None,
        "delivery": tells,
        "delivery_channel": tell_on,
        "app_ids": apps,
        "priority": priority,
        "reads_only_from_apps": reads_only,
    }
    sent = {name: value for name, value in fields.items() if value is not None}
    if due is not None:
        sent["due"] = read_due(due, zone) if due else None
    hidden: dict[str, object] = {
        name: value
        for name, value in {"flags": flags, "parent_id": part_of}.items()
        if value is not None
    }
    if worth_until is not None:
        hidden["expires_at"] = read_time(worth_until, "worth_until", zone) if worth_until else None
    await _apply(
        user_id,
        task_id,
        zone,
        _Edit(
            fields=sent,
            by_gaia=ByGaia(read_agent_configurable(config).conversation_id),
            hidden=hidden,
            step=_next_step(check_again, waits_on, waiting_for, zone),
            add_steps=add_steps or (),
            tick_steps=tick_steps or (),
            remove_steps=remove_steps or (),
            builds_on=builds_on or (),
            record=record,
            add_rule=add_rule,
            drop_rule=drop_rule,
        ),
    )
    shown = await _shown(user_id, task_id, zone)
    await _show(user_id, TaskCardAction.UPDATED, [task_id])
    return {"result": "Saved.", "task": shown}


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


@tool
@with_rate_limiting(_WRITES)
@_tells_refusals
async def complete_task(
    config: RunnableConfig,
    task_id: str,
    outcome: Annotated[str, "What was achieved, for its log"],
    learned: Annotated[MaybeText, "Only what would make such work go better next time"] = None,
    stop_repeating: Annotated[
        bool, "Only when what a GAIA task repeats for is over for good"
    ] = False,
) -> Answer:
    """Finish a task and its subtasks as soon as its goal is met; do not wait to be told.

    The user's own repeating to-do is ticked for today only. A run of a task finishes it with its
    record's done instead.
    """
    user_id = get_user_id(config)
    zone = await _zone(user_id)
    task = await reading.require_task(user_id, task_id)
    triggers = (await task_trigger_repository.for_tasks(user_id, [task_id])).get(task_id, [])
    is_gaias = task.assignee is TaskAssignee.GAIA
    if is_gaias and is_repeating(triggers) and not stop_repeating:
        raise rule_broken(
            "This one repeats, and one finished run doesn't end it: leave it. If the user asked to "
            "stop it for good, set stop_repeating"
        )
    await _finish(user_id, task, zone, TaskRecord(log=f"Finished: {outcome}", learned=learned))
    await _show(user_id, TaskCardAction.FINISHED, [task_id])
    if not is_gaias:
        return {"result": "Ticked."}
    target = RecordTarget(type=ShortLinkTargetType.TODO_DELIVERABLE, id=task_id)
    if await attach_link(user_id, target) is None:
        return {"result": "Finished."}
    return {"result": f"Finished. {LINK_NOTE} Link to the result: {link_placeholder(target)}"}


@tool
@with_rate_limiting(_WRITES)
@_tells_refusals
async def delete_tasks(
    config: RunnableConfig,
    task_ids: Annotated[list[str], "Every task to delete; each goes with its subtasks and history"],
) -> Answer:
    """Delete tasks for good. Only when the user asks for it to be gone; done is complete_task."""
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
    create_task,
    update_task,
    start_task_when,
    stop_starting_task,
    complete_task,
    delete_tasks,
    run_task,
    list_tasks,
    get_task,
    search_tasks,
    find_events,
    event_fields,
]
