"""
Tracked-todo LangChain tools for the executor agent.

Lifecycle and metadata only. The working notes (canvas.md / activity.md) are
files under /workspace/gaia-tasks/ that the agent reads and edits with the
ordinary file tools; see ``app.services.gaia_task_files``.
"""

from datetime import UTC, datetime
from typing import Annotated, cast

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.agents.tools.tracked_todo_fields import (
    apply_field_updates,
    get_user_tz,
    gives_sub_todo_rules,
    parse_next_check,
    plan_creation_schedule,
)
from app.agents.tools.tracked_todo_formatting import (
    format_canvas_match,
    format_create_output,
    format_open_state_refusal,
    format_refused_create_output,
    format_tracked_todo_full,
    lifetime_text,
    parse_action,
    parse_conditions,
    parse_match,
    render_catalog,
    repeat_cooldown_of,
)
from app.config.oauth_config import get_integration_by_id
from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.constants.todos import (
    GAIA_TRACKED_LABEL,
    LIST_TRACKED_TODOS_LIMIT,
    MAX_NEXT_CHECK_AHEAD,
    NEXT_CHECK_DURATION,
    TodoCompleter,
    WaitingOn,
)
from app.constants.trigger_gates import GateAuthor
from app.constants.triggers import DEFAULT_COOLDOWN_SECONDS
from app.db.repositories.todos import todo_repository
from app.db.vector.canvas_vectors import search_canvas_context
from app.models.agent_models import get_user_id, read_agent_configurable
from app.models.brief_settings_models import BriefFreeDelivery
from app.models.short_link_models import RecordTarget, ShortLinkTargetType
from app.models.todo_models import (
    ExternalRef,
    ExternalRefSource,
    Priority,
    TodoDocument,
    TodoUpdate,
    UpdateFieldInputs,
    default_delivery,
)
from app.models.trigger_gate_models import AuthoredGate, GateCondition
from app.models.trigger_subscription_models import (
    ConditionMatch,
    SubscriptionAction,
    TriggerSubscription,
    stored_deadline,
)
from app.services.briefing.held import release_on_tell_me_now
from app.services.integrations.user_integrations import get_connected_integration_ids
from app.services.links.placeholders import LINK_NOTE, link_placeholder
from app.services.links.service import attach_link
from app.services.todo_activity import (
    ActivityFacts,
    agent_actor,
    record_field_changes,
    record_waiting_change,
)
from app.services.todos.account_refs import owned_gmail_thread_ref, watched_account_id
from app.services.todos.errors import (
    CanvasShapeError,
    ExternalRefTakenError,
    OpenStateError,
    SubTodoParentError,
    UnwatchedTodoKeptError,
)
from app.services.todos.open_state import (
    NEXT_CHECK_HINT,
    WAITING_ON_CHOICES,
    open_state_problems,
    state_after,
    touches_open_state,
)
from app.services.todos.tracked_lifecycle import (
    complete_tracked_todo as complete_tracked_todo_service,
    schedule_execution,
)
from app.services.tracked_todo_service import require_sub_todo_parent, tracked_todo_service
from app.services.triggers.subscription_service import (
    SubscriptionError,
    register_subscription,
    unregister_subscription,
)
from app.services.triggers.subscription_validation import validate_scope
from shared.py.analytics.catalog.properties import Identifier
from shared.py.wide_events import log

_DELIVERY_DESC = (
    "Where a run's result goes: 'now' may message the user's chat app when it finds something "
    "that matters (routine runs never do); 'silent' sends nothing. Default 'now'; a sub-todo "
    "reports to its parent's runs instead. The user's setting: change it only when they ask to "
    "stop or resume hearing about this todo. A silent run can still call send_notification "
    "when something genuinely needs them."
)
_PARENT_TODO_DESC = (
    "ID of the open tracked todo this is one piece of (a thread todo the inbox desk opens). The "
    "sub-todo obeys its parent's Standing rules, reports to the parent's runs instead of the "
    "user, and is completed or deleted with it. One level deep."
)
# Nobody gave a background run's sub-todo rules, and its parent's Standing rules already bind it.
SUB_TODO_STANDING_RULES_REFUSAL = (
    "Error: not created: a sub-todo opened by a background run starts with an empty Standing rules "
    "section. Standing rules hold only the user's own instructions, and its parent's already "
    "bind it; put what you noticed under Context and call again. Nothing was saved."
)
_SCHEDULED_AT_DESC = (
    "When GAIA next looks at this todo; required without a recurrence. An ISO datetime with the "
    "user's offset (never 'Z' unless they say UTC) taken from the work's own deadline or event, "
    "never a time of day you chose, or a duration from now: '30m', '4h', '3d', '1w'. "
    f"{NEXT_CHECK_HINT} At most {MAX_NEXT_CHECK_AHEAD.days} days out: a longer wait looks again "
    "by then. With a delta recurrence ('daily', 'every_4h') it is the first-fire anchor; with a "
    "cron one OMIT it."
)
_WAITING_ON_DESC = (
    "What this todo waits for until scheduled_at; required without a "
    f"recurrence: {WAITING_ON_CHOICES}."
)


async def _schedule_execution_after_create(
    todo_id: str, parsed_scheduled_at: datetime
) -> str | None:
    """Hand the new todo to the scheduler; translate any failure into user-facing text."""
    try:
        await schedule_execution(todo_id, parsed_scheduled_at)
    except Exception as e:
        log.warning(
            "tracked_todo.schedule_after_create_failed",
            todo_id=todo_id,
            error=str(e),
        )
        return (
            f"Error: the tracked todo was created (ID: {todo_id}) but scheduling failed: {e}. "
            f"The todo exists but will NOT execute automatically."
        )
    return None


def _gmail_thread_ref(gmail_thread_id: str | None) -> ExternalRef | None:
    if not gmail_thread_id:
        return None
    return ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id=gmail_thread_id)


async def _references_refusal(
    user_id: str, references: list[str], todo_id: str | None = None
) -> str | None:
    """Refuse reference ids that name none of the user's other tracked todos; None when all do.

    A run reads its references' Learnings, so a foreign, untracked or mistyped id must not link.
    """
    docs = await todo_repository.find_by_ids(user_id, references)
    tracked = {doc.id for doc in docs if GAIA_TRACKED_LABEL in doc.labels and doc.id != todo_id}
    unknown = [ref for ref in references if ref not in tracked]
    if not unknown:
        return None
    return (
        f"Error: no other tracked todo of this user has the id {', '.join(unknown)}. "
        "Nothing was saved; pass ids from list_tracked_todos or search_todo_context."
    )


async def _unconnected_refusal(user_id: str, needs_integrations: list[str]) -> str | None:
    """Refuse a todo whose later runs need a service that is not connected; None when all are."""
    connected = await get_connected_integration_ids(user_id)
    missing = [iid for iid in needs_integrations if iid not in connected]
    if not missing:
        return None
    names = ", ".join(
        integration.name if (integration := get_integration_by_id(iid)) else iid for iid in missing
    )
    return (
        f"Error: {names} is not connected, so no later run of this todo could do its work. "
        "Nothing was saved. Activate it first (activation brings the user its connect card) "
        "and create the todo once it is connected."
    )


async def _creation_refusal(
    config: RunnableConfig,
    references: list[str] | None,
    parent_todo_id: str | None,
    initial_canvas: str | None,
    needs_integrations: list[str] | None,
    gmail_thread_id: str | None,
) -> str | None:
    """Return why a create is refused before anything is saved, or None to go ahead.

    A thread watch needs Gmail whether or not the caller listed it.
    """
    user_id = get_user_id(config)
    if references and (refusal := await _references_refusal(user_id, references)):
        return refusal
    if gives_sub_todo_rules(config, parent_todo_id, initial_canvas):
        return SUB_TODO_STANDING_RULES_REFUSAL
    needed = list(needs_integrations or [])
    if gmail_thread_id and GMAIL_INTEGRATION_ID not in needed:
        needed.append(GMAIL_INTEGRATION_ID)
    if needed:
        return await _unconnected_refusal(user_id, needed)
    return None


async def _link_refusal(
    user_id: str, todo_id: str, references: list[str] | None, parent_todo_id: str | None
) -> str | None:
    """Refuse links the update may not make; None when every link is allowed."""
    if references and (refusal := await _references_refusal(user_id, references, todo_id)):
        return refusal
    if parent_todo_id:
        try:
            await require_sub_todo_parent(user_id, parent_todo_id, child_id=todo_id)
        except SubTodoParentError as refused:
            return f"Error: {refused.message} Nothing was saved."
    return None


def _refused_create_text(
    refused: OpenStateError
    | ExternalRefTakenError
    | SubTodoParentError
    | CanvasShapeError
    | SubscriptionError
    | UnwatchedTodoKeptError,
    user_tz_name: str,
) -> str:
    """Tell the model why the service refused the create."""
    if isinstance(refused, OpenStateError):
        return format_open_state_refusal(refused.problems, user_tz_name, refused="created")
    return format_refused_create_output(refused)


@tool
async def create_tracked_todo(
    config: RunnableConfig,
    title: Annotated[str, "Short title for the tracked todo"],
    description: Annotated[str | None, "What this todo is tracking"] = None,
    initial_canvas: Annotated[
        str | None, "Initial canvas content (markdown); omit it for the template."
    ] = None,
    labels: Annotated[list[str] | None, "Labels; gaia-tracked is added automatically."] = None,
    priority: Annotated[Priority, "Priority"] = Priority.NONE,
    scheduled_at: Annotated[str | None, _SCHEDULED_AT_DESC] = None,
    waiting_on: Annotated[WaitingOn | None, _WAITING_ON_DESC] = None,
    recurrence: Annotated[
        str | None,
        "How often to repeat: 'daily', 'weekly', 'every_4h', 'every_1h', or a 5-field cron that "
        "fires at most once an hour, in the user's own wall-clock time (never add an offset). "
        "'0 9,20 * * *' is ONE recurrence with two fires a day, not two todos.",
    ] = None,
    due_date: Annotated[
        str | None,
        "Deadline, an ISO datetime with the user's timezone offset. May be in the past: an "
        "overdue todo still needs doing.",
    ] = None,
    expires_at: Annotated[
        str | None,
        "When this todo stops mattering, done or not: an ISO datetime with the user's timezone "
        "offset (never 'Z' unless they say UTC). 'Check if the package arrived' expires in 3 "
        "days; due_date is when it should be done by.",
    ] = None,
    delivery: Annotated[
        BriefFreeDelivery | None,
        _DELIVERY_DESC,
    ] = None,
    gmail_thread_id: Annotated[
        str | None,
        "The Gmail thread id when the todo is about an email thread; it then watches the thread "
        "for new mail and for the user's own replies. A thread has one open todo: creating "
        "another returns that one for you to update, and a completed one is reopened with its "
        "history.",
    ] = None,
    gmail_account: Annotated[
        str | None,
        "With gmail_thread_id: the Gmail account you fetched the thread from, by its listed "
        "name. Required when the user has several.",
    ] = None,
    references: Annotated[
        list[str] | None,
        "IDs of the user's other tracked todos this one builds on, usually completed ones from "
        "search_todo_context. Every run reads their Learnings.",
    ] = None,
    parent_todo_id: Annotated[str | None, _PARENT_TODO_DESC] = None,
    done_when: Annotated[
        list[str] | None,
        "The checkable conditions that make it done, one each, from what the user actually "
        "wants ('the feature is live for users', not 'a PR exists'). Every run checks them "
        "before closing. Set it on every tracked todo.",
    ] = None,
    evidence: Annotated[
        str | None,
        "Where proof of each condition shows up and how a run checks it: a connected service "
        "and what to look for there, a thread, a page, or the user's word. Prefer the user's "
        "own patterns (their skills and standing instructions).",
    ] = None,
    needs_integrations: Annotated[
        list[str] | None,
        "Integration ids its later runs depend on (['gmail'] to watch for replies). Nothing is "
        "created while one is not connected.",
    ] = None,
    reads_only_from_apps: Annotated[
        bool,
        "True when its runs may only read from the user's apps: any app tool that changes "
        "something is refused. Its own canvas and memory still work.",
    ] = False,
) -> str:
    """
    Create a tracked todo: a GAIA-managed todo with a working-memory canvas.

    It shows on the user's todos page, but GAIA owns it: canvas.md holds what is true now
    (standing rules, key IDs, current state, learnings), activity.md what happened, and a
    schedule or recurrence wakes GAIA to act on it. The user's own action items are not this.

    Create one ONLY when GAIA performs or schedules a real action on an external system that
    it must remember, follow up on or repeat: an email awaiting a reply, an issue to see
    through, recurring work, a multi-step initiative. Judge the work by what it does, not by
    what it reports: work that only reads (fetching, listing, searching, summarizing) never
    qualifies, however complex or frequent, and saving a summary is NOT tracking. Recurring
    work that also writes on the user's behalf does, even when it ends in a summary. Search
    first (search_todo_context) and update a match instead of creating a duplicate.

    Every open todo has a next step, so none is forgotten: a recurrence, or waiting_on plus
    scheduled_at. To wait on the user, ask_user instead. Read the
    "tracked-todo-working-memory" skill before creating one with a schedule.
    """
    user_id = get_user_id(config)
    # conversation_id lives in `configurable`, not `metadata` (matching
    # reminder_tool). None for a non-chat root (onboarding/REST).
    configurable = read_agent_configurable(config)
    source_conversation_id = configurable.conversation_id

    # The user's timezone computes a cron's first fire and says "now" in a refusal.
    user_tz_name = await get_user_tz(user_id)

    planned = plan_creation_schedule(
        recurrence,
        scheduled_at,
        due_date,
        expires_at,
        {"waiting_on": waiting_on} if waiting_on else {},
        user_tz_name,
    )
    if isinstance(planned, str):
        return planned
    if refusal := await _creation_refusal(
        config,
        references,
        parent_todo_id,
        initial_canvas,
        needs_integrations,
        gmail_thread_id,
    ):
        return refusal

    external_ref = await owned_gmail_thread_ref(user_id, gmail_thread_id, gmail_account)
    if isinstance(external_ref, str):
        return external_ref
    try:
        created = await tracked_todo_service.create_tracked_todo(
            user_id=user_id,
            title=title,
            description=description,
            initial_canvas=initial_canvas,
            labels=labels,
            priority=priority,
            source_conversation_id=source_conversation_id,
            delivery=delivery,
            external_ref=external_ref,
            references=references,
            parent_todo_id=parent_todo_id,
            schedule=planned.update,
            done_when=done_when or (),
            evidence=evidence,
            # A restricted run cannot hand its work a wider reach than its own.
            reads_only_from_apps=reads_only_from_apps or configurable.apps_read_only,
        )
    except (
        OpenStateError,
        ExternalRefTakenError,
        SubTodoParentError,
        CanvasShapeError,
        SubscriptionError,
        UnwatchedTodoKeptError,
    ) as refused:
        return _refused_create_text(refused, user_tz_name)

    # The service may have moved the first check (an email's own deadline); queue the saved one.
    first_fire = created.todo.scheduled_at if planned.first_fire else None
    if first_fire:
        schedule_error = await _schedule_execution_after_create(created.todo.id, first_fire)
        if schedule_error:
            return schedule_error

    return format_create_output(created, first_fire, user_tz_name, planned.notes)


@tool
async def search_todo_context(
    config: RunnableConfig,
    query: Annotated[str, "Search query to find relevant tracked todo context"],
    top_k: Annotated[int, "Max results to return"] = 5,
    include_completed: Annotated[
        bool,
        "Include completed todos in search results (default True for full history)",
    ] = True,
) -> str:
    """
    Semantic search across all tracked todo canvases for the current user.

    Use to find relevant context from existing tracked todos before
    creating a new one or to recall details from past work.
    """
    user_id = get_user_id(config)

    matches = await search_canvas_context(
        query=query,
        user_id=user_id,
        top_k=top_k,
        include_completed=include_completed,
    )

    if not matches:
        return "No matching tracked todo context found."

    return "\n".join(format_canvas_match(match) for match in matches)


@tool
async def complete_tracked_todo(
    config: RunnableConfig,
    todo_id: Annotated[str, "ID of the tracked todo to complete"],
    summary: Annotated[str, "One or two sentences describing what was achieved"],
    stop_recurrence: Annotated[
        bool,
        "True only when the user asked to stop a recurring todo entirely; it then closes "
        "with its schedule.",
    ] = False,
) -> str:
    """Complete a tracked todo: mark done and flag its canvas as completed in search.

    Call on your own as soon as the goal is clearly resolved: the fix is live
    and verified, the PR is merged, the external system shows done, the watched
    event arrived and is handled, or the user confirmed it. Do not wait for the
    user to report it or ask for closure. Use the regular todo update for
    partial completion or status changes only. Never repeat the todo ID in
    user-visible text.

    Refuses a todo with an active recurrence unless stop_recurrence is set: one
    finished run never ends a standing schedule.
    """
    user_id = get_user_id(config)

    doc = await todo_repository.get(todo_id, user_id=user_id)
    if doc is None:
        return f"Error: could not complete tracked todo {todo_id}, not found or missing vfs_path"
    if doc.hidden:
        return f"Error: tracked todo {todo_id} is GAIA's own standing work and is never completed."
    if doc.recurrence and not stop_recurrence:
        return (
            f"Error: tracked todo {todo_id} still has an active recurrence "
            f"({doc.recurrence}). One finished run never ends a standing schedule: "
            "leave it open, or if the user asked to stop it entirely, call "
            "complete_tracked_todo again with stop_recurrence=true."
        )

    success = await complete_tracked_todo_service(
        todo_id=todo_id, user_id=user_id, summary=summary, by=TodoCompleter.GAIA
    )
    if not success:
        return f"Error: could not complete tracked todo {todo_id}, not found or missing vfs_path"
    # Linked here, not in the service: this is the one completion path that hands
    # the result to the user. Sweeps, sub-todo cascades and the UI share nothing.
    deliverable = RecordTarget(type=ShortLinkTargetType.TODO_DELIVERABLE, id=todo_id)
    link = await attach_link(user_id, deliverable)
    if link is None:
        return f"Tracked todo {todo_id} completed and archived."
    return (
        f"Tracked todo {todo_id} completed and archived. {LINK_NOTE} Link to the result: "
        f"{link_placeholder(deliverable)}"
    )


async def _rollback_stale_move(user_id: str, todo_id: str, parent_todo_id: str) -> str | None:
    """Re-check a move after its write; roll back when the parent closed meanwhile."""
    try:
        await require_sub_todo_parent(user_id, parent_todo_id)
    except SubTodoParentError:
        await todo_repository.update(
            todo_id, user_id=user_id, update=TodoUpdate(parent_todo_id=None)
        )
        return (
            f"Error: the parent no longer accepts sub-todos, "
            f"so moving todo {todo_id} under it was rolled back. "
            "Reopen the parent first, or pick an open one."
        )
    return None


async def _save_field_update(
    existing: TodoDocument, update: TodoUpdate, actor: ActivityFacts
) -> str | None:
    """Persist a field update and move the scheduled run; an error string when refused."""
    problems = (
        open_state_problems(state_after(existing, update), datetime.now(UTC))
        if touches_open_state(update)
        else []
    )
    if problems:
        return format_open_state_refusal(
            problems, await get_user_tz(existing.user_id), refused="updated"
        )
    if await todo_repository.update(existing.id, user_id=existing.user_id, update=update) is None:
        return f"Error: tracked todo {existing.id} not found or not a tracked todo."
    # A real datetime here (agent-passed or cron-derived) means the ARQ job moves.
    if update.scheduled_at is not None:
        await schedule_execution(existing.id, update.scheduled_at)
    await record_field_changes(existing.id, existing.user_id, update, by=actor)
    await record_waiting_change(existing.id, existing.user_id, update, by=actor)
    await release_on_tell_me_now(existing.user_id, [existing.id], update.delivery)
    # The link check and this write are two separate writes: when the parent
    # closed in between, the move is rolled back rather than completing the
    # user's open todo out from under them.
    if update.parent_todo_id is not None:
        return await _rollback_stale_move(existing.user_id, existing.id, update.parent_todo_id)
    return None


@tool
async def update_tracked_todo(
    config: RunnableConfig,
    todo_id: Annotated[str, "ID of the tracked todo to update"],
    labels: Annotated[
        list[str] | None,
        "The todo's whole new label list, always with 'gaia-tracked' in it.",
    ] = None,
    due_date: Annotated[
        str | None, "Deadline, an ISO datetime with the user's timezone offset."
    ] = None,
    priority: Annotated[Priority | None, "Priority"] = None,
    scheduled_at: Annotated[str | None, _SCHEDULED_AT_DESC] = None,
    waiting_on: Annotated[WaitingOn | None, _WAITING_ON_DESC] = None,
    recurrence: Annotated[
        str | None,
        "How often to repeat: 'daily', 'weekly', 'every_4h', 'every_1h', or a 5-field cron that "
        "fires at most once an hour, in the user's own wall-clock time.",
    ] = None,
    expires_at: Annotated[
        str | None,
        "When this todo stops mattering, done or not: an ISO datetime with the user's timezone "
        "offset.",
    ] = None,
    references: Annotated[
        list[str] | None,
        "IDs of the user's other tracked todos to add to its references. Every run reads their "
        "Learnings.",
    ] = None,
    delivery: Annotated[
        BriefFreeDelivery | None,
        _DELIVERY_DESC,
    ] = None,
    parent_todo_id: Annotated[
        str | None, "Move this todo under that parent as its sub-todo. " + _PARENT_TODO_DESC
    ] = None,
) -> str:
    """Update an existing tracked todo's labels, dates, priority, schedule, delivery or links.

    Pass '' to clear due_date, recurrence or expires_at; an open todo must keep a next check.
    Its working notes are files: edit /workspace/gaia-tasks/<folder>/canvas.md or activity.md
    with the file tools.
    """
    user_id = get_user_id(config)

    update_fields: dict[str, object] = {}
    notes: list[str] = []
    inputs = UpdateFieldInputs(
        labels=labels,
        due_date=due_date,
        priority=priority,
        scheduled_at=scheduled_at,
        recurrence=recurrence,
        expires_at=expires_at,
    )
    if error := await apply_field_updates(inputs, user_id, update_fields, notes):
        return error
    plain_fields = {
        "waiting_on": waiting_on,
        "delivery": delivery,
        "parent_todo_id": parent_todo_id or None,
    }
    update_fields.update({name: value for name, value in plain_fields.items() if value is not None})

    if not update_fields and not references:
        return "No fields to update. Provide at least one field to change."

    # Validate the resulting state against the existing doc — the in-call guards
    # alone can't catch corruption when the DB already has scheduling fields set.
    existing = await todo_repository.get(todo_id, user_id=user_id)
    if not existing:
        return f"Error: tracked todo {todo_id} not found or not a tracked todo."
    if refusal := await _link_refusal(user_id, todo_id, references, parent_todo_id):
        return refusal
    if parent_todo_id and delivery is None:
        # Moved under a parent, a todo reports like a new sub-todo of its kind unless told otherwise.
        update_fields["delivery"] = default_delivery(
            parent_todo_id=parent_todo_id, external_ref=existing.external_ref
        )

    if update_fields:
        actor = agent_actor(read_agent_configurable(config).conversation_id)
        update = TodoUpdate.model_validate(update_fields)
        if error := await _save_field_update(existing, update, actor):
            return error
    updated_keys = list(update_fields)
    if references:
        if (
            await todo_repository.add_references(todo_id, user_id=user_id, references=references)
            is None
        ):
            return f"Error: tracked todo {todo_id} was gone before its references were saved."
        updated_keys.append("references")

    msg = f"Updated tracked todo {todo_id}: {', '.join(updated_keys)}"
    if notes:
        msg += "\nNotes:\n  - " + "\n  - ".join(notes)
    return msg


@tool
async def list_tracked_todos(
    config: RunnableConfig,
    labels: Annotated[
        list[str] | None,
        "Only todos carrying every one of these labels, e.g. ['needs-reply'].",
    ] = None,
    gmail_thread_id: Annotated[
        str | None,
        "Only the open todo that owns this Gmail thread, if there is one.",
    ] = None,
    parent_todo_id: Annotated[
        str | None,
        "Only the open sub-todos of this tracked todo.",
    ] = None,
) -> str:
    """List active tracked todos with full metadata, optionally filtered.

    Returns open tracked todos, most recently updated first, with their
    ID, title, labels, due_date, scheduled_at, recurrence, expires_at, priority,
    age, watches, the email thread a thread todo owns, and a sub-todo's parent. Use
    this when you need a complete picture of tracked work, beyond the ACTIVE TRACKED
    TODOS context block (which folds sub-todos into a count), or to read the todos in
    one state by label (e.g. every thread waiting on a reply), the todo for one
    thread, or the sub-todos of one todo.
    """
    user_id = get_user_id(config)

    docs = await todo_repository.list_active_tracked(
        user_id,
        limit=LIST_TRACKED_TODOS_LIMIT,
        labels=labels,
        external_ref=_gmail_thread_ref(gmail_thread_id),
        parent_todo_id=parent_todo_id,
    )
    if not docs:
        if labels or gmail_thread_id or parent_todo_id:
            return "No active tracked todos match those filters."
        return "No active tracked todos."

    now = datetime.now(UTC)
    lines = [format_tracked_todo_full(doc, now) for doc in docs]
    return f"Active tracked todos ({len(docs)}):\n\n" + "\n\n".join(lines)


@tool
async def list_trigger_fields(
    trigger_name: Annotated[
        str,
        "GAIA trigger slug, e.g. 'gmail_new_message', 'calendar_event_starting_soon', "
        "'slack_new_message'. Call with a wrong name to get the full list of "
        "subscribable triggers back.",
    ],
) -> str:
    """Show exactly what an integration trigger delivers, before subscribing to it.

    Returns the trigger's matchable fields with types, descriptions and example
    values, which fields are deliberately not matchable and why, and the operators
    each type accepts. Call this first whenever you are about to watch a trigger
    you have not used in this conversation: the conditions you write must name
    real fields, and this is where you learn what they are instead of guessing.
    """
    return render_catalog(trigger_name)


def _ends_differently(
    stored: TriggerSubscription,
    max_fires: int | None,
    expires_at: str | None,
    parsed_expires_at: datetime | None,
) -> bool:
    """Whether a retry asked for another lifetime than the watch it matched.

    A duration names no instant, so a retry given one matches any stored deadline.
    """
    if stored.max_fires != max_fires:
        return True
    if expires_at is None:
        return stored.expires_at is not None
    if NEXT_CHECK_DURATION.fullmatch(expires_at.strip()):
        return stored.expires_at is None
    return stored.expires_at != stored_deadline(cast(datetime, parsed_expires_at))


@tool
async def subscribe_todo_to_trigger(
    config: RunnableConfig,
    todo_id: Annotated[str, "ID of the tracked todo that should watch for this event"],
    # Identifier-typed: a slug analytics cannot carry fails the args schema before registering.
    trigger_name: Annotated[Identifier, "GAIA trigger slug to watch, e.g. 'gmail_new_message'"],
    action: Annotated[
        str,
        "What to do when it fires: 'execute' (run the todo with the event in its "
        "context), 'notify' (tell the user, change nothing), 'complete' (mark the "
        "todo done), or 'unblock' (clear its waiting label).",
    ],
    conditions: Annotated[
        list[dict[str, str | int | float]] | None,
        "Narrowing tests. Each is "
        "{'field_name': ..., 'operator': ..., 'value': ...} using fields from "
        "list_trigger_fields. Omit to fire on every event for this trigger, which is only "
        "sensible for a trigger already scoped to one channel or calendar.",
    ] = None,
    match: Annotated[
        str,
        "How the conditions combine: 'all' (every condition must hold, the "
        "default) or 'any' (fire if any one holds). For an OR of several ANDs, "
        "make several 'all' subscriptions instead.",
        # parse_match lowercases before ConditionMatch(), so the default's CASE
        # is unobservable ("ALL" behaves identically to "all") — mutating it is a
        # provably-equivalent mutant with no possible killing test.
    ] = "all",  # pragma: no mutate
    cooldown_seconds: Annotated[
        int, "Minimum gap between two fires of this subscription."
    ] = DEFAULT_COOLDOWN_SECONDS,
    scope: Annotated[
        dict[str, str | bool | int | float | list[str]] | None,
        "Which resource the trigger watches, e.g. {'repos': ['owner/name']} for a github "
        "trigger, {'minutes_before_start': 60} for calendar_event_starting_soon. NOT a payload "
        "condition: per-resource triggers (github, slack, sheets, notion, linear, asana) never "
        "fire without it.",
    ] = None,
    account: Annotated[
        str | None,
        "Only events on this one connected account, by its listed name or id (e.g. the "
        "user's work inbox). Omit to watch every account on the integration.",
    ] = None,
    runs_only_when: Annotated[
        GateCondition | None,
        "Only with action 'execute': one short sentence about the event itself, naming which "
        "events are worth running the todo for, e.g. 'The reply confirms the invoice is paid or "
        "asks about it.' GAIA skips an event that clearly fails it, so keep it broad: an event "
        "the todo would act on must pass. Omit it when every matching event should run.",
    ] = None,
    max_fires: Annotated[
        int | None,
        "End the subscription after this many fires (at least 1). Omit to keep firing until "
        "it is removed or expires.",
    ] = None,
    expires_at: Annotated[
        str | None,
        "End the subscription at this time: an ISO datetime with the user's timezone offset "
        "(never 'Z' unless they say UTC), or a duration from now ('4h', '3d'). If it has "
        "never fired by then, the todo wakes so you can tell the user. Omit for no deadline.",
    ] = None,
    ignore_repeats_of: Annotated[
        list[str] | None,
        "Fields from list_trigger_fields that together name what one event is about (e.g. "
        "['integration_id', 'account_label']). With ignore_repeats_for_hours, an event about the "
        "same thing as one that already fired this watch is dropped.",
    ] = None,
    ignore_repeats_for_hours: Annotated[
        int | None,
        "With ignore_repeats_of: how long one subject's fire holds off its repeats (at least 1).",
    ] = None,
) -> str:
    """Wake a tracked todo when an integration event happens, not only on a schedule.

    For a todo waiting on something outside GAIA: a reply to an email, a calendar event about
    to start, an issue changing, a row landing in a sheet.

    Write conditions against real payload fields: call list_trigger_fields first when unsure
    what a trigger delivers or which scope it needs. Obvious mistakes are repaired and reported
    back; anything ambiguous is rejected with the fields that do exist, so correct it and call
    again. Nothing is ever quietly widened to make it fit.

    For a one-shot watch ("when X happens, do Y, but only until 11pm"), pass max_fires=1 with
    expires_at: it fires once and ends, or ends at the deadline.
    """
    user_id = get_user_id(config)

    parsed_expires_at, expiry_error = (
        parse_next_check(expires_at, "expires_at") if expires_at is not None else (None, None)
    )
    arg_errors = [expiry_error] if expiry_error else []
    parsed_action = parse_action(action)
    if parsed_action is None:
        valid = ", ".join(a.value for a in SubscriptionAction)
        arg_errors.append(f"Error: '{action}' is not a valid action. Valid actions: {valid}.")
    parsed_match = parse_match(match)
    if parsed_match is None:
        valid = ", ".join(m.value for m in ConditionMatch)
        arg_errors.append(f"Error: '{match}' is not a valid match mode. Valid modes: {valid}.")
    # The None checks only narrow types: each None above already added an error.
    if arg_errors or parsed_action is None or parsed_match is None:  # pragma: no mutate
        return "\n".join(arg_errors)

    repeat_cooldown = repeat_cooldown_of(ignore_repeats_of, ignore_repeats_for_hours)
    if isinstance(repeat_cooldown, str):
        return f"Error: {repeat_cooldown}"

    parsed_conditions, condition_error = parse_conditions(conditions or [])
    if condition_error:
        return f"Error: {condition_error}\n\n{render_catalog(trigger_name)}"

    scope_errors = validate_scope(trigger_name, scope)
    if scope_errors:
        return f"Error: {' '.join(scope_errors)}\n\n{render_catalog(trigger_name)}"

    trigger_data = scope or None
    account_id = await watched_account_id(user_id, trigger_name, account) if account else None
    if account and account_id is None:
        return f"Error: no connected account for {trigger_name} is named {account!r}."

    try:
        gate = (
            None
            if runs_only_when is None
            else AuthoredGate(condition=runs_only_when, author=GateAuthor.GAIA)
        )
        subscription, outcome, created = await register_subscription(
            todo_id=todo_id,
            user_id=user_id,
            trigger_name=trigger_name,
            conditions=parsed_conditions,
            action=parsed_action,
            match=parsed_match,
            cooldown_seconds=cooldown_seconds,
            trigger_data=trigger_data,
            account_id=account_id,
            gate=gate,
            max_fires=max_fires,
            expires_at=parsed_expires_at,
            repeat_cooldown=repeat_cooldown,
        )
    except SubscriptionError as e:
        # The catalog rides along on failure so the retry has what it needs.
        return f"Error: could not subscribe: {e}\n\n{render_catalog(trigger_name)}"

    if not created and (
        subscription.gate != gate
        or _ends_differently(subscription, max_fires, expires_at, parsed_expires_at)
    ):
        runs_on = (
            f"runs only when: {subscription.gate.display_condition}"
            if subscription.gate
            else "runs on every event"
        )
        return (
            f"Todo {todo_id} already watches {trigger_name} with these settings "
            f"(subscription id: {subscription.id}{lifetime_text(subscription)}), so nothing new "
            f"was stored and it still {runs_on}. To change its runs_only_when, max_fires or "
            "expires_at, unsubscribe it and subscribe again."
        )

    lines = [
        f"Todo {todo_id} is now watching {trigger_name} and will {parsed_action} when it fires.",
        f"Subscription id: {subscription.id}{lifetime_text(subscription)}",
    ]
    if outcome.repairs:
        lines.append("Repaired automatically: " + "; ".join(r.reason for r in outcome.repairs))
    return "\n".join(lines)


@tool
async def unsubscribe_todo_from_trigger(
    config: RunnableConfig,
    todo_id: Annotated[str, "ID of the tracked todo"],
    subscription_id: Annotated[
        str, "Subscription id, as shown by list_tracked_todos on the todo's Watching line"
    ],
) -> str:
    """Stop a tracked todo watching one event it subscribed to.

    Use when the thing it was waiting for is no longer relevant but the todo is
    still open. Completing a todo tears its watches down on its own, so you do not
    need to call this first.
    """
    user_id = get_user_id(config)

    removed = await unregister_subscription(todo_id, user_id, subscription_id)
    if not removed:
        return f"No subscription {subscription_id} on todo {todo_id}."
    return f"Todo {todo_id} has stopped watching {removed.trigger_name}."


tools = [
    create_tracked_todo,
    search_todo_context,
    complete_tracked_todo,
    update_tracked_todo,
    list_tracked_todos,
    list_trigger_fields,
    subscribe_todo_to_trigger,
    unsubscribe_todo_from_trigger,
]
