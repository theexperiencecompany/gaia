"""The task tools: everything GAIA does with the user's Tasks page, theirs and its own."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import wraps
from typing import Annotated, Final, Literal, ParamSpec

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.agents.tools.task_inputs import (
    StartInput,
    Starts,
    read_check,
    read_due,
    read_start,
    read_time,
)
from app.agents.tools.task_wording import Shown, show_match, show_row, show_task
from app.agents.tools.trigger_fields import render_catalog
from app.constants.notifications import NotificationChannel
from app.constants.task_work import CANVAS_STANDING_RULES_SECTION, TaskCompleter, WaitingOn
from app.constants.tasks import (
    TASK_OPEN_MAX,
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
from app.services.tasks.notes import add_to_activity, first_canvas, their_note
from app.services.tasks.state import is_repeating
from app.services.tasks.threads import open_thread
from app.services.workflow.trigger_search import TriggerSearchService
from app.utils.errors import AppError

P = ParamSpec("P")
Answer = dict[str, object]

_WRITES: Final = "task_operations"
_LIST_MAX: Final = 50
_SEARCH_MAX: Final = 10
_EVENTS_MAX: Final = 15
#: Who a task is for, as the tools say it.
Who = Literal["user", "gaia"]
CheckAgain = Annotated[
    str | None,
    "When GAIA looks at this again if nothing wakes it sooner: '4h', '3d', '1w' or an ISO time, "
    "at most two weeks out (look again then and set the next). Hours when urgent, days for normal "
    "work. For what should happen at a time the user gave, use starts instead.",
]
WaitsOn = Annotated[
    WaitingOn | None,
    "With check_again: event (a reply or change starts it; check_again is the backup), time "
    "(nothing outside to wait for), sub_todos (its subtasks do the work), unplanned (noted, no "
    "plan yet).",
]
WaitingFor = Annotated[
    str | None,
    "What it waits for, as the user reads it on the task: 'Rahul to reply about the contract'.",
]


def _tells_refusals(run: Callable[P, Awaitable[Answer]]) -> Callable[P, Awaitable[Answer]]:
    """Answer the model with why a request was refused, so it can put it right."""

    @wraps(run)
    async def answered(*args: P.args, **kwargs: P.kwargs) -> Answer:
        try:
            return await run(*args, **kwargs)
        except AppError as refused:
            why = " ".join(part for part in (refused.message, refused.fix) if part)
            return {"error": f"{why}. Nothing was saved." if not why.endswith(".") else why}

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
        raise rule_broken(
            "Standing rules hold only the user's own words, and nobody is in this run. Put what "
            "you noticed under Context"
        )


async def _the_same_already(user_id: str, request: TaskCreateRequest) -> TaskDocument | None:
    """Return the user's open task that says just what this one would, so asking twice makes one."""
    alike = [
        task
        for task in await task_repository.list_open(user_id, limit=TASK_OPEN_MAX)
        if task.title.casefold() == request.title.casefold()
        and task.assignee is request.assignee
        and task.is_reminder == request.is_reminder
        and (task.due_on, task.due_time)
        == ((request.due.on, request.due.time) if request.due else (None, None))
    ]
    triggers = await task_trigger_repository.for_tasks(user_id, [task.id for task in alike])
    wanted = sorted(getattr(trigger, "cron", "") or trigger.kind for trigger in request.triggers)
    return next(
        (
            task
            for task in alike
            if sorted(t.cron or t.kind for t in triggers.get(task.id, []) if t.set_by == "user")
            == wanted
        ),
        None,
    )


@tool
@with_rate_limiting(_WRITES)
@_tells_refusals
async def create_task(
    config: RunnableConfig,
    title: Annotated[
        str,
        "Short and plain: 'Call the dentist', 'Contract with Rahul'. Never its date, time or "
        "priority: those change, and have their own place.",
    ],
    who: Annotated[
        Who,
        "Who does it. user: something they do themselves, a to-do or a reminder. gaia: something "
        "GAIA does, now, later, again and again, or when something happens.",
    ],
    details: Annotated[
        str | None,
        "For gaia: what to do each time, complete enough to work from alone, in plain words and "
        "with no tool names. Keep the fields, format and time window they asked for; leave out when "
        "it starts and where the result goes, which starts and tells hold. For user: only what they "
        "said beyond the title and the date, or nothing.",
    ] = None,
    due: Annotated[
        str | None,
        "The day it is due, '2026-10-02', or with a time, '2026-10-02T17:00', on the user's clock. "
        "How long from now when they said it so: '30m', '2h', '3d'.",
    ] = None,
    remind: Annotated[
        bool,
        "For who=user: ring at the due time, or each time it repeats, wherever the user is. For "
        "every 'remind me'.",
    ] = False,
    starts: Starts = None,
    check_again: CheckAgain = None,
    waits_on: WaitsOn = None,
    waiting_for: WaitingFor = None,
    only_when_asked: Annotated[
        bool, "For who=gaia: nothing starts it but the user, from its page or by asking"
    ] = False,
    tells: Annotated[
        TaskDelivery | None,
        "How the user hears of each result of a gaia task. now: as soon as it has something worth "
        "telling. brief: in their next daily brief. silent: only on the task itself. Set it from "
        "what they said; otherwise leave it out.",
    ] = None,
    tell_on: Annotated[
        NotificationChannel | None,
        "Only when they named where to be told or reminded: an app, or mobile for their phone",
    ] = None,
    apps: Annotated[
        list[str] | None,
        "Ids of the connected apps a gaia task needs, e.g. ['gmail']. It waits for one that is "
        "not connected yet, so offer to connect it.",
    ] = None,
    priority: Annotated[Priority, "Only when they said how important it is"] = Priority.NONE,
    checklist: Annotated[list[str] | None, "Its steps, when they gave some"] = None,
    part_of: Annotated[
        str | None,
        "Id of the task this is a piece of. A subtask follows that task's Standing rules, reports "
        "to it rather than to the user, and is finished with it. One level only.",
    ] = None,
    builds_on: Annotated[
        list[str] | None, "Ids of earlier tasks whose lessons its runs should read"
    ] = None,
    done_when: Annotated[
        list[str] | None,
        "For who=gaia: what must be true for it to be done, each checkable: 'the feature is live "
        "for users', not 'work on it'. Every run checks them.",
    ] = None,
    evidence: Annotated[
        str | None,
        "Where proof of that shows up and how a run reads it: a connected app, a thread, a page, "
        "the user's word.",
    ] = None,
    notes: Annotated[
        str | None,
        "Its first notes, on the user's own tasks too: a note they asked to keep on it, or what "
        "is worth remembering already (key ids, state, context)",
    ] = None,
    email_thread: Annotated[
        str | None,
        "The Gmail thread id when it is about one thread. The task then starts on every message in "
        "it, and a thread has one task: if it has one already, that one comes back.",
    ] = None,
    email_account: Annotated[
        str | None, "With email_thread: the Gmail account it is in, when the user has several"
    ] = None,
    flags: Annotated[
        list[TaskFlag] | None, "With email_thread: what the thread asks for or waits on"
    ] = None,
    worth_until: Annotated[
        str | None,
        "When it stops mattering whether or not it is done (ISO or '2w'): 'did the parcel arrive'. "
        "Not the due date.",
    ] = None,
    reads_only: Annotated[
        bool,
        "For who=gaia: it may only read from the user's apps; anything that changes one is refused",
    ] = False,
) -> Answer:
    """Put something on the user's Tasks page: a to-do, a reminder, or work GAIA does for them.

    One place holds all of it. Read the request for who acts and when:
    - "add milk to my list", "I need to renew my passport by Friday": who=user, due.
    - "remind me to call mum at 6": who=user, due with the time, remind=true. "In 20 minutes": due='20m'.
    - "remind me to stretch every weekday at 11": who=user, remind=true, starts=[schedule].
    - "every Monday send me my meetings", "when a client emails, draft a reply": who=gaia, starts.
    - "tell me when this drops below 40", "let me know if they put new dates up", "when a story
      about Postgres is on this page": who=gaia, starts=[watch] and nothing else.
    - "email Rahul and follow up if he goes quiet": send it now, then who=gaia, email_thread,
      waits_on=event, check_again='3d'.
    - "after the report is done, post it to Slack": who=gaia, starts=[task].

    Make one for GAIA when it has to come back to something: work that repeats or waits, a promise
    to follow up, anything it changed in an app that the user may ask about later. Work you finish
    now and nobody will ask about needs none. GAIA keeps one per effort: search_tasks first,
    and change the one there is. What the user asks to have on their list is always a new one.

    A gaia task always has something that starts it, or a time to look again; only_when_asked is
    for one the user starts. When a detail that changes the outcome is missing, ask_user.
    """
    user_id = get_user_id(config)
    run = read_agent_configurable(config)
    zone = await _zone(user_id)
    _refuse_invented_rules(run, part_of, notes)
    is_gaias = who == TaskAssignee.GAIA
    if is_gaias:
        _refuse_for_an_outside_app(run)
    if details and details.strip(" .").casefold() == title.casefold():
        details = None
    request = TaskCreateRequest(
        title=title,
        body=details if is_gaias else their_note(details, notes, done_when or [], evidence),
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
    if is_gaias and step is None and not (request.triggers or only_when_asked):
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
        if isinstance(ref, str) or ref is None or step is None:
            raise rule_broken(ref if isinstance(ref, str) else "A thread task needs check_again")
        opened = await open_thread(user_id, ref, request, zone, extras, step)
        task, said = (
            opened.task,
            _about_thread(was_open=opened.was_open, came_back=opened.came_back),
        )
    elif not is_gaias and (same := await _the_same_already(user_id, request)) is not None:
        task, said = same, "They already have this one; nothing was added."
        if request.body and request.body not in (same.body or ""):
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
            "update_task and its canvas.md."
        )
    if came_back:
        return (
            "This thread's finished task is open again, with its history. Bring its canvas.md's "
            "Current State up to date; your notes were not written."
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


@unit_of_work
async def _apply(user_id: str, task_id: str, zone: str, edit: _Edit) -> None:
    """Make every change of an edit, or none when one is refused."""
    if edit.fields:
        await writing.update_task(
            user_id,
            task_id,
            TaskUpdateRequest.model_validate(edit.fields),
            zone,
            TaskCompleter.GAIA,
            edit.by_gaia,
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


@tool
@with_rate_limiting(_WRITES)
@_tells_refusals
async def update_task(
    config: RunnableConfig,
    task_id: Annotated[str, "The task, by the id a task tool or your context gave"],
    title: str | None = None,
    details: Annotated[str | None, "Replaces what it says; '' clears it"] = None,
    who: Annotated[Who | None, "Hand it over: to GAIA, or back to the user"] = None,
    due: Annotated[str | None, "A day or a day and time, as in create_task; '' clears it"] = None,
    remind: bool | None = None,
    check_again: CheckAgain = None,
    waits_on: WaitsOn = None,
    waiting_for: WaitingFor = None,
    paused: Annotated[bool | None, "True switches it off until false switches it back on"] = None,
    reopen: Annotated[bool, "Open a finished task again"] = False,
    tells: Annotated[
        TaskDelivery | None, "How the user hears of it: now, brief or silent; only if they ask"
    ] = None,
    tell_on: Annotated[
        NotificationChannel | None, "Only when they named the app or their phone (mobile)"
    ] = None,
    apps: Annotated[list[str] | None, "Replaces the apps it needs"] = None,
    priority: Priority | None = None,
    add_steps: Annotated[list[str] | None, "New checklist lines"] = None,
    tick_steps: Annotated[list[str] | None, "Ids of checklist lines that are done"] = None,
    remove_steps: Annotated[list[str] | None, "Ids of checklist lines to take away"] = None,
    part_of: Annotated[str | None, "Make it a subtask of this task"] = None,
    builds_on: Annotated[list[str] | None, "More earlier tasks its runs should read"] = None,
    flags: Annotated[
        list[TaskFlag] | None, "Replaces what its mail thread asks for; [] clears it"
    ] = None,
    worth_until: Annotated[str | None, "When it stops mattering; '' clears it"] = None,
    reads_only: bool | None = None,
) -> Answer:
    """Change a task. Only what you pass changes.

    When it starts is start_task_when and stop_starting_task. Finishing it is complete_task. What
    GAIA knows about it is canvas.md and activity.md in its folder: edit those files.

    A run of a task that nothing else will start again ends by finishing it, or with check_again
    here.
    """
    user_id = get_user_id(config)
    zone = await _zone(user_id)
    if who == TaskAssignee.GAIA:
        _refuse_for_an_outside_app(read_agent_configurable(config))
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

    Before an event you have not used in this conversation, call event_fields for its real fields.
    Key it on what names the thing you wait for (a sender's domain, an order number), not on broad
    words, or it starts for nothing. For "the next time X happens, but only until 11", set
    max_times=1 and until.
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
async def _finish(user_id: str, task_id: str, zone: str, outcome: str | None) -> None:
    """Finish a task and put what was achieved, if anything, on its record."""
    await writing.update_task(
        user_id, task_id, TaskUpdateRequest(is_done=True), zone, TaskCompleter.GAIA
    )
    if outcome is not None:
        now = datetime.now(UTC).isoformat(timespec="seconds")
        await add_to_activity(user_id, task_id, f"- {now} Finished: {outcome}")


@tool
@with_rate_limiting(_WRITES)
@_tells_refusals
async def complete_task(
    config: RunnableConfig,
    task_id: str,
    outcome: Annotated[str, "One or two sentences on what was achieved, for the record"],
    stop_repeating: Annotated[
        bool, "True only when the user wants a repeating GAIA task to end for good"
    ] = False,
) -> Answer:
    """Finish a task, with its subtasks. The user's own repeating to-do is ticked for today only.

    Finish a task of yours as soon as its goal is met: the reply came and is handled, the change is
    live, the user confirmed. Do not wait to be told. Write what you learned in its canvas.md first.
    One finished run never finishes a task that repeats.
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
    await _finish(user_id, task_id, zone, outcome if is_gaias else None)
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
    who: Annotated[Who | None, "Only the user's own, or only GAIA's"] = None,
    states: Annotated[
        list[TaskState] | None,
        "Only these: open (not started), running, waiting (on something outside or the user), "
        "scheduled (once, later), standing (repeats or listens), on_demand, paused, done",
    ] = None,
    due_by: Annotated[str | None, "Only those due on or before this day, '2026-10-02'"] = None,
    needs_user: Annotated[bool, "Only those stuck until the user does something"] = False,
    part_of: Annotated[str | None, "Only the subtasks of this task"] = None,
    email_thread: Annotated[str | None, "Only the task about this Gmail thread"] = None,
    flags: Annotated[list[TaskFlag] | None, "Only those with every one of these flags"] = None,
    title_has: Annotated[
        str | None, "Only those with these words in the title or checklist"
    ] = None,
) -> Answer:
    """List tasks: open ones and those finished today, or every finished one with states=['done'].

    Without filters it is the whole page, the user's and GAIA's. For "what's on my plate", "what
    are you working on", "what's due this week". To find one by what it was about, search_tasks.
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
    about = set()
    if email_thread is not None:
        about = {task.id for task in await task_repository.about_thread(user_id, email_thread)}
    rows = [
        task
        for task in page.tasks
        if (who is None or task.assignee == who)
        and (not states or task.state in states)
        and (last_day is None or (task.due_on is not None and task.due_on <= last_day))
        and (not needs_user or task.needs is not None)
        and (part_of is None or task.parent_id == part_of)
        and (email_thread is None or task.id in about)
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
