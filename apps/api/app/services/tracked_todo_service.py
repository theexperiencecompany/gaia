"""
Tracked todo service — Postgres-backed lifecycle for GAIA's working memory todos.

A tracked todo is a regular todo with:
- vfs_path (display label) set to /workspace/gaia-tasks/{todo_id}
- 'gaia-tracked' label
- canvas_content field (agent-written recall doc: canvas.md)
- activity_content field (chronological log: activity.md; agent + run markers)
- log_content field (system-written audit trail: log.md)

Canvas and activity are indexed together in Postgres by the storage layer.

Canvas and log content live on the todo document itself — see
app/services/todo_canvas_storage.py for the storage primitives. No
JuiceFS / FUSE mount is required, so tracked todos work in every dev mode.
"""

from collections.abc import Sequence
from datetime import UTC, datetime

from app.constants.todos import (
    ACTION_NEEDED_LABEL,
    ACTIVE_TRACKED_SUMMARY_LIMIT,
    CANVAS_DONE_WHEN_SECTION,
    CANVAS_EVIDENCE_SECTION,
    CANVAS_STANDING_RULES_SECTION,
    GAIA_TRACKED_LABEL,
    MAX_NEXT_CHECK_AHEAD,
    REOPEN_CLEARED_SCHEDULE_FIELDS,
    REOPEN_RESET_COUNTERS,
    TodoActivityEvent,
    TodoCompleter,
)
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.todos import todo_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.db.vector.canvas_vectors import (
    CanvasRow,
    update_canvas_embedding,
)
from app.models.scheduler_models import DeactivationReason
from app.models.todo_models import (
    ExternalRef,
    ExternalRefSource,
    Priority,
    TodoDocument,
    TodoModel,
    TodoResponse,
    TodoUpdate,
    TrackedTodoCreation,
    default_delivery,
)
from app.services.analytics_service import capture
from app.services.briefing.run_times import next_brief_at, user_brief_slots
from app.services.canvas_markdown import (
    canvas_problems,
    normalize_canvas,
    with_section_appended,
)
from app.services.gaia_tasks_fs import schedule_gaia_tasks_sync
from app.services.hil.their_words import words_end_at
from app.services.question_service import open_todo_questions
from app.services.storage._vfs_common import folder_name
from app.services.todo_activity import (
    ActivityFacts,
    activity_line,
    agent_actor,
    field_change_lines,
    record_field_changes,
    record_waiting_change,
    waiting_change_line,
)
from app.services.todo_canvas_storage import (
    append_log,
    build_vfs_label,
    canvas_row,
    repair_notes,
)
from app.services.todos.errors import (
    CanvasShapeError,
    ExternalRefTakenError,
    SubTodoParentError,
    UnwatchedTodoKeptError,
)
from app.services.todos.external_ref_watch import watch_external_ref
from app.services.todos.open_state import (
    describe_open_state,
    next_occurrence,
    reopened_next_step,
    require_open_state,
)
from app.services.todos.todo_service import (
    TodoService,
    raise_ref_taken,
    reopening_todos,
    require_project,
    todo_responses,
)
from app.services.todos.tracked_lifecycle import complete_tracked_todo, schedule_execution
from app.services.triggers.todo_trigger_window import release_trigger_events_held_while_paused
from app.utils.timezone import Timezone
from shared.py.analytics import UserId
from shared.py.analytics.catalog.todos import TodosRefReopened
from shared.py.wide_events import log

CANVAS_TEMPLATE = """# {title}

## Standing rules
<!-- the user's instructions for how this todo behaves, one line each with the date given; every run obeys them over its defaults; never removed unless the user retracts one -->

## Done when
<!-- the checkable conditions that make this done, one per line; every run checks them before closing -->

## Evidence
<!-- where proof of each condition will show up and how to check it (a connected service, a thread, a page, the user's word) -->

## Key Details
<!-- email addresses, thread IDs, calendar IDs, issue IDs: everything needed to take action -->

## Current State
<!-- what is true RIGHT NOW; rewrite after every action -->

## Context
<!-- accumulated context from signals, related information, decisions made, open questions -->

## Learnings
<!-- written on completion: what worked, what did not, timing insights, reusable patterns -->
"""


def _with_ownership(canvas: str, done_when: Sequence[str], evidence: str | None) -> str:
    """Write the todo's done conditions and its evidence source into their sections."""
    conditions = [c.strip() for c in done_when if c.strip()]
    if conditions:
        lines = "\n".join(f"- {c}" for c in conditions)
        canvas = with_section_appended(canvas, CANVAS_DONE_WHEN_SECTION, lines)
    if evidence and evidence.strip():
        canvas = with_section_appended(canvas, CANVAS_EVIDENCE_SECTION, evidence.strip())
    return canvas


def starting_canvas(title: str, standing_rules: Sequence[str] = ()) -> str:
    """Render the template canvas with standing rules the todo starts out obeying."""
    canvas = CANVAS_TEMPLATE.format(title=title)
    heading = f"## {CANVAS_STANDING_RULES_SECTION}\n"
    # Rules go under the section's comment line; it is the last such heading, as a title can read like it.
    after_comment = canvas.index("\n", canvas.rindex(heading) + len(heading)) + 1
    rules = "".join(f"- {rule}\n" for rule in standing_rules)
    return canvas[:after_comment] + rules + canvas[after_comment:]


async def _discard_unwatched_todo(todo_id: str, user_id: str, watch_error: Exception) -> None:
    """Delete a todo whose watch failed; UnwatchedTodoKeptError names it when the delete fails too."""
    try:
        await TodoService.delete_todo(todo_id, user_id)
    except Exception as delete_error:
        log.error(
            "tracked_todo.unwatched_discard_failed",
            todo_id=todo_id,
            user_id=user_id,
            error=str(delete_error),
            error_type=type(delete_error).__name__,
        )
        raise UnwatchedTodoKeptError(todo_id, watch_error) from delete_error


async def require_sub_todo_parent(
    user_id: str, parent_todo_id: str, *, child_id: str | None = None
) -> None:
    """Refuse a parent that is not an open, top-level tracked todo of the user.

    child_id names an existing todo being moved under it, which must be open, not the
    parent itself, and without sub-todos of its own: sub-todos go one level deep.
    """
    parent = await todo_repository.get(parent_todo_id, user_id=user_id)
    if parent is None:
        raise SubTodoParentError(f"The user has no open tracked todo with the id {parent_todo_id}.")
    if GAIA_TRACKED_LABEL not in parent.labels:
        raise SubTodoParentError(
            f'"{parent.title}" is not a tracked todo, so it cannot have sub-todos.'
        )
    if parent.completed:
        raise SubTodoParentError(f'"{parent.title}" is completed; a sub-todo needs an open parent.')
    if parent.parent_todo_id is not None:
        raise SubTodoParentError(
            f'"{parent.title}" is itself a sub-todo; sub-todos go one level deep.'
        )
    if child_id is None:
        return
    if child_id == parent_todo_id:
        raise SubTodoParentError("A todo cannot be its own parent.")
    child = await todo_repository.get(child_id, user_id=user_id)
    if child is not None and child.completed:
        raise SubTodoParentError(
            f"{child_id} is completed; only an open todo can become a sub-todo."
        )
    if child is not None and GAIA_TRACKED_LABEL not in child.labels:
        raise SubTodoParentError(
            f"{child_id} is not a tracked todo, so it cannot become a sub-todo."
        )
    if await todo_repository.find_sub_todos(user_id, [child_id]):
        raise SubTodoParentError(f"{child_id} has sub-todos of its own, so it cannot become one.")


async def _reconcile_parent_completion(user_id: str, parent_todo_id: str, child_id: str) -> None:
    """Complete a newborn sub-todo whose parent closed while it was being created.

    Re-running the link check here catches the insert the completion's sweeps
    missed. Only a newborn is completed; a moved todo keeps its work.
    """
    try:
        await require_sub_todo_parent(user_id, parent_todo_id)
    except SubTodoParentError:
        await complete_tracked_todo(
            child_id,
            user_id,
            summary="Parent completed while this sub-todo was being created.",
            by=TodoCompleter.SYSTEM,
        )


async def _active_todo_first(
    docs: list[TodoDocument], user_id: str, active_todo_id: str | None
) -> None:
    """Put the run's own todo first in docs, fetching it when the listing left it out.

    A sub-todo is never in the top-level listing, and neither is a todo past its limit.
    """
    if not active_todo_id:
        return
    for i, d in enumerate(docs):
        if d.id == active_todo_id:
            docs.insert(0, docs.pop(i))
            return
    active = await todo_repository.get(active_todo_id, user_id=user_id)
    if active is not None and not active.completed:
        docs.insert(0, active)


def _format_due_string(due_date: datetime | None, now: datetime) -> str:
    """Render the due-date suffix:  due(Nd),  OVERDUE(Nd), or empty."""
    if not due_date:
        return ""
    days_until = (due_date - now).days
    if days_until < 0:
        return f" OVERDUE({-days_until}d)"
    return f" due({days_until}d)"


def _format_tracked_todo_line(
    doc: TodoDocument,
    now: datetime,
    active_todo_id: str | None,
    sub_todo_counts: dict[str, int],
    questions: dict[str, str],
) -> str:
    """Format one tracked-todo doc as a context-injection summary line."""
    age_days = (now - doc.created_at).days
    last_update = (now - (doc.activity_at or now)).days
    labels = [lbl for lbl in doc.labels if lbl != GAIA_TRACKED_LABEL]
    labels_str = f" [{', '.join(labels)}]" if labels else ""
    prefix = "⭐ ACTIVE " if doc.id == active_todo_id else ""
    family = ""
    if doc.parent_todo_id:
        family = f" | sub-todo of {doc.parent_todo_id}"
    elif open_sub_todos := sub_todo_counts.get(doc.id):
        family = f" | {open_sub_todos} open sub-todos"
    question = questions.get(doc.id)
    asked = f' | waiting on the user\'s answer to "{question}"' if question else ""
    return (
        f'  {prefix}"{doc.title}"{labels_str}{_format_due_string(doc.due_date, now)}'
        f" ({age_days}d old, updated {last_update}d ago){family}"
        f" | {describe_open_state(doc, now)}{asked}"
        f" | ID: {doc.id} | files: /workspace/gaia-tasks/{folder_name(doc.id, doc.title)}/"
    )


async def _action_needed_first_check(
    user_id: str,
    labels: Sequence[str],
    external_ref: ExternalRef | None,
    schedule: TodoUpdate,
    now: datetime,
) -> TodoUpdate:
    """Return the schedule with an action-needed email todo's first check set by the email, never a guessed hour.

    The email's own deadline when it is still ahead (looked at again by the next-check limit when it is further out), otherwise the next brief, which
    lists the todo. Any other todo, and a user with no brief, keeps the schedule it came with.
    """
    if (
        external_ref is None
        or external_ref.source is not ExternalRefSource.GMAIL_THREAD
        or ACTION_NEEDED_LABEL not in labels
    ):
        return schedule
    deadline = schedule.due_date
    if deadline is not None and deadline > now:
        return schedule.model_copy(
            update={"scheduled_at": min(deadline, now + MAX_NEXT_CHECK_AHEAD)}
        )
    user = await user_repository.get(user_id)
    if user is None:
        raise LookupError(f"Cannot schedule an email todo for unknown user {user_id}")
    briefs = (await briefing_state_repository.state_for(user_id)).schedule
    brief = next_brief_at(
        user_brief_slots(user, briefs), now.astimezone(Timezone.parse_strict(user.timezone).tzinfo)
    )
    return schedule.model_copy(update={"scheduled_at": brief}) if brief else schedule


class TrackedTodoService:
    """Manages VFS lifecycle for tracked (GAIA working memory) todos.

    All methods are static — the service holds no instance state. The
    tracked_todo_service singleton is kept for call-site compatibility.
    """

    @staticmethod
    async def create_tracked_todo(
        user_id: str,
        title: str,
        description: str | None = None,
        project_id: str | None = None,
        priority: Priority = Priority.NONE,
        labels: list[str] | None = None,
        initial_canvas: str | None = None,
        source_conversation_id: str | None = None,
        delivery: WorkflowDelivery | None = None,
        external_ref: ExternalRef | None = None,
        references: list[str] | None = None,
        parent_todo_id: str | None = None,
        schedule: TodoUpdate | None = None,
        done_when: Sequence[str] = (),
        evidence: str | None = None,
        reads_only_from_apps: bool = False,
        reopen_completed: bool = True,
    ) -> TrackedTodoCreation:
        """Create a todo with its canvas (done_when / evidence in their sections), activity and log.

        external_ref makes it that object's one open, watching todo; when that todo is completed
        it is reopened instead, unless reopen_completed is False (then it stays closed and raises
        ExternalRefTakenError). Raises OpenStateError, SubTodoParentError, CanvasShapeError and
        UnwatchedTodoKeptError (watch and rollback failed).
        """
        if parent_todo_id is not None:
            await require_sub_todo_parent(user_id, parent_todo_id)
        if delivery is None:
            delivery = default_delivery(parent_todo_id=parent_todo_id, external_ref=external_ref)
        all_labels = list(labels or [])
        if GAIA_TRACKED_LABEL not in all_labels:
            all_labels.append(GAIA_TRACKED_LABEL)
        schedule = await _action_needed_first_check(
            user_id, all_labels, external_ref, schedule or TodoUpdate(), datetime.now(UTC)
        )
        require_open_state(
            TodoDocument(user_id=user_id, title=title, labels=all_labels).model_copy(
                update=schedule.model_dump(exclude_unset=True)
            ),
            datetime.now(UTC),
        )
        previous = (
            await todo_repository.find_latest_by_external_ref(user_id, external_ref)
            if external_ref is not None
            else None
        )
        if previous is not None and previous.completed:
            if not reopen_completed:
                raise ExternalRefTakenError(previous)
            # As on a new todo, a schedule field the create leaves out ends up empty; the
            # project, description, references and priority it does not give stay as they were.
            if project_id is not None:
                await require_project(user_id, project_id)
            given = {
                "project_id": project_id,
                "description": description,
                "references": references,
                "priority": None if priority is Priority.NONE else priority,
            }
            reopen = TodoUpdate.model_validate(
                {
                    **dict.fromkeys(REOPEN_CLEARED_SCHEDULE_FIELDS),
                    **dict.fromkeys(REOPEN_RESET_COUNTERS, 0),
                    **schedule.model_dump(exclude_unset=True),
                    "title": title,
                    "labels": all_labels,
                    "delivery": delivery,
                    "reads_only_from_apps": reads_only_from_apps,
                    "parent_todo_id": parent_todo_id,
                    # What they typed for the finished work lets nothing of the new work run unasked.
                    "source_conversation_id": source_conversation_id,
                    "worded_through_seq": await words_end_at(source_conversation_id, user_id),
                    **{field: value for field, value in given.items() if value is not None},
                }
            )
            reopened = await TrackedTodoService._reopen_for_its_ref(
                previous,
                reopen,
                schedule,
                done_when=done_when,
                evidence=evidence,
                actor=agent_actor(source_conversation_id),
            )
            return TrackedTodoCreation(todo=reopened, reopened=True)

        todo = TodoModel(
            title=title,
            description=description,
            project_id=project_id,
            priority=priority,
            labels=all_labels,
            delivery=delivery,
            references=references or [],
            scheduled_at=schedule.scheduled_at,
            recurrence=schedule.recurrence,
            due_date=schedule.due_date,
            expires_at=schedule.expires_at,
            reads_only_from_apps=reads_only_from_apps,
        )
        canvas_content = initial_canvas or CANVAS_TEMPLATE.format(title=title)
        # Models still compose an "## Activity Log" (or skip a section) inside
        # initial_canvas; keep canvas.md in the template's shape from the first write.
        canvas_content, moved_activity = normalize_canvas(canvas_content)
        canvas_content = _with_ownership(canvas_content, done_when, evidence)
        if problems := canvas_problems(canvas_content):
            raise CanvasShapeError(problems)
        # Read before the insert: a failure after it leaves a to-do without its files behind.
        worded_through = await words_end_at(source_conversation_id, user_id)
        result = await TodoService.create_todo(
            todo, user_id, external_ref=external_ref, parent_todo_id=parent_todo_id
        )
        todo_id = result.id

        vfs_path = build_vfs_label(todo_id)
        now = datetime.now(UTC)
        # Moved legacy entries come first (oldest-first, like the migration); the
        # creation entries stay last so an edit-append has a line to anchor on,
        # and models reach for edit before write.
        actor = agent_actor(source_conversation_id)
        waiting_line = waiting_change_line(schedule, by=actor, at=now)
        created = "\n".join(
            [
                activity_line(TodoActivityEvent.CREATED, actor, at=now),
                *field_change_lines(schedule, by=actor, at=now),
                *([waiting_line] if waiting_line else []),
            ]
        )
        activity_content = "\n\n".join(p for p in (moved_activity, created) if p)
        log_content = f"# System Log: {title}\n"

        await todo_repository.update(
            todo_id,
            user_id=user_id,
            update=TodoUpdate(
                vfs_path=vfs_path,
                canvas_content=canvas_content,
                activity_content=activity_content,
                log_content=log_content,
                source_conversation_id=source_conversation_id,
                worded_through_seq=worded_through,
                waiting_on=schedule.waiting_on,
            ),
        )

        if external_ref is not None:
            try:
                await watch_external_ref(todo_id, user_id, external_ref, ())
            except Exception as watch_error:
                # Unwatched, it would still hold the ref and answer every retry as a duplicate.
                await _discard_unwatched_todo(todo_id, user_id, watch_error)
                raise

        await update_canvas_embedding(
            CanvasRow(
                todo_id=todo_id,
                user_id=user_id,
                text="\n\n".join(p for p in (canvas_content, activity_content) if p),
            )
        )

        result.vfs_path = vfs_path
        log.info(
            "tracked_todo.created",
            todo_id=todo_id,
            user_id=user_id,
            title=title,
            vfs_path=vfs_path,
        )
        if parent_todo_id is not None:
            await _reconcile_parent_completion(user_id, parent_todo_id, todo_id)
        schedule_gaia_tasks_sync(user_id)
        return TrackedTodoCreation(todo=result, reopened=False)

    @staticmethod
    async def _reopen_for_its_ref(
        previous: TodoDocument,
        update: TodoUpdate,
        schedule: TodoUpdate,
        *,
        done_when: Sequence[str],
        evidence: str | None,
        actor: ActivityFacts,
    ) -> TodoResponse:
        """Reopen the completed todo a create's outside object already had, as that create.

        update carries the create's title, labels, delivery, family and schedule, plus the
        description, references and priority it gave. canvas.md, activity.md and the chat keep
        the todo's history; done_when and evidence join its canvas, initial_canvas is not written.
        """
        if previous.external_ref is None:
            raise ValueError(f"Todo {previous.id} has no outside object to reopen for")
        user_id = previous.user_id
        # An older canvas can still hold activity or repeated sections; repair it as a create would.
        stored, moved_activity = normalize_canvas(
            previous.canvas_content or CANVAS_TEMPLATE.format(title=previous.title)
        )
        canvas = _with_ownership(stored, done_when, evidence)
        if problems := canvas_problems(canvas):
            raise CanvasShapeError(problems)
        notes: dict[str, str] = {"canvas_content": canvas}
        if moved_activity:
            notes["activity_content"] = "\n\n".join(
                p for p in (moved_activity, previous.activity_content) if p
            )
        update = TodoUpdate.model_validate(
            {
                **update.model_dump(exclude_unset=True),
                **notes,
                "completed": False,
                "completed_at": None,
            }
        )
        async with reopening_todos(user_id, [previous.id], reopening=True, by=actor):
            try:
                written = await todo_repository.update_if_completed(
                    previous.id, user_id, update=update
                )
            except AlreadyExistsError as taken:
                # Another create opened a todo for the object after the lookup.
                await raise_ref_taken(user_id, previous.external_ref, taken)
            if written is None:
                # A concurrent create reopened it first; that open todo owns the object now.
                holder = await todo_repository.find_open_by_external_ref(
                    user_id, previous.external_ref
                )
                if holder is None:
                    raise LookupError(
                        f"Todo {previous.id} was neither completed nor open to reopen"
                    )
                raise ExternalRefTakenError(holder)
        await record_field_changes(previous.id, user_id, schedule, by=actor)
        await record_waiting_change(previous.id, user_id, schedule, by=actor)

        reopened = await todo_repository.get(previous.id, user_id=user_id)
        if reopened is None:
            raise LookupError(f"Todo {previous.id} vanished right after it was reopened")
        row = canvas_row(reopened)
        if row is not None:
            await update_canvas_embedding(row)
        log.info(
            "tracked_todo.reopened_for_ref",
            todo_id=reopened.id,
            user_id=user_id,
            ref_source=previous.external_ref.source.value,
        )
        capture(
            UserId(user_id),
            TodosRefReopened(todo_id=reopened.id, ref_source=previous.external_ref.source.value),
        )
        if reopened.parent_todo_id is not None:
            await _reconcile_parent_completion(user_id, reopened.parent_todo_id, reopened.id)
        (response,) = await todo_responses(user_id, [reopened])
        return response

    @staticmethod
    async def get_active_tracked_summary(user_id: str, active_todo_id: str | None = None) -> str:
        """Format active top-level tracked todos, each with its open sub-todo count.

        When active_todo_id is provided, that todo (a sub-todo included) is pinned at
        the top with an ⭐ ACTIVE marker so the agent can identify the run's bound canvas.
        """
        docs = await todo_repository.list_active_tracked(
            user_id, limit=ACTIVE_TRACKED_SUMMARY_LIMIT, top_level=True
        )
        await _active_todo_first(docs, user_id, active_todo_id)
        if not docs:
            return ""

        counts = await todo_repository.count_open_sub_todos(user_id, [doc.id for doc in docs])
        now = datetime.now(UTC)
        lines = ["ACTIVE TRACKED TODOS:"]
        questions = await open_todo_questions(user_id)
        lines.extend(
            _format_tracked_todo_line(doc, now, active_todo_id, counts, questions) for doc in docs
        )
        return "\n".join(lines)

    @staticmethod
    async def system_log(todo_id: str, user_id: str, event_type: str, details: str) -> None:
        """Append a system log entry to a tracked todo's log.

        Called by code (not agent) for audit trail. Agent writes to canvas.
        """
        now = datetime.now(UTC)
        await append_log(
            todo_id,
            user_id,
            f"\n## {now.isoformat()} [{event_type}]\n- {details}\n",
        )

    @staticmethod
    @unit_of_work
    async def normalize_stored_canvas(doc: TodoDocument) -> bool:
        """Repair a canvas into the template's shape (see normalize_canvas). True when it wrote.

        Activity inside the canvas (legacy sections, append-mode dated entries,
        "Activity Log (append)" and the like) moves to activity_content, first,
        because it predates anything written to activity.md since.
        """
        if not doc.canvas_content:
            return False
        canvas, moved = normalize_canvas(doc.canvas_content)
        if canvas == doc.canvas_content:
            return False
        parts = [p for p in (moved, doc.activity_content) if p]
        notes = TodoUpdate(canvas_content=canvas, activity_content="\n\n".join(parts))
        if await repair_notes(doc.id, doc.user_id, notes, expected_updated_at=doc.updated_at):
            return True
        # Lost a revision race (or the snapshot went stale): re-read once and
        # retry against fresh content. A concurrent agent write wins over the
        # migration, so a second mismatch just skips until the next sweep.
        fresh = await todo_repository.get(doc.id, user_id=doc.user_id)
        if fresh is None or not fresh.canvas_content:
            return False
        canvas, moved = normalize_canvas(fresh.canvas_content)
        if canvas == fresh.canvas_content:
            return False
        parts = [p for p in (moved, fresh.activity_content) if p]
        notes = TodoUpdate(canvas_content=canvas, activity_content="\n\n".join(parts))
        repaired = await repair_notes(
            fresh.id, fresh.user_id, notes, expected_updated_at=fresh.updated_at
        )
        return repaired is not None

    @staticmethod
    async def rearm_reopened(user_id: str, todo_ids: Sequence[str]) -> None:
        """Give each reopened tracked todo left without a schedule its next step back, and queue it."""
        hours = await user_repository.get_hours(user_id)
        if hours is None:
            raise LookupError(f"Reopened todos {list(todo_ids)} belong to no user {user_id}")
        now = datetime.now(UTC)
        for doc in await todo_repository.find_by_ids(user_id, list(todo_ids)):
            if doc.completed:
                continue
            if doc.scheduled_at is not None:
                await schedule_execution(doc.id, doc.scheduled_at)
                continue
            step = reopened_next_step(doc, hours.timezone, now)
            armed = await todo_repository.update_if_scheduled_at(
                doc.id, user_id, expected=None, update=step
            )
            if armed is None or armed.scheduled_at is None:
                # Scheduled by someone else since it was read; that schedule stands.
                continue
            await record_field_changes(doc.id, user_id, step, by=agent_actor(None))
            await record_waiting_change(doc.id, user_id, step, by=agent_actor(None))
            await schedule_execution(doc.id, armed.scheduled_at)

    @staticmethod
    async def _rearm_resumed(todo: TodoDocument) -> None:
        """Queue a resumed todo's due run now and replay the trigger events held while it was paused.

        The job is armed for the stored occurrence so the stale-fire guard runs it; when
        a job for that same occurrence is still queued, it is the run and none is added.
        A hidden todo owes nobody its missed run: it waits for its next one.
        """
        if todo.hidden and todo.recurrence:
            hours = await user_repository.get_hours(todo.user_id)
            todo = todo.model_copy(
                update={
                    "scheduled_at": next_occurrence(
                        todo.recurrence, hours.timezone if hours else None
                    )
                }
            )
            await todo_repository.update(
                todo.id, user_id=todo.user_id, update=TodoUpdate(scheduled_at=todo.scheduled_at)
            )
        if todo.scheduled_at is not None:
            await schedule_execution(
                todo.id, todo.scheduled_at, defer_until=max(todo.scheduled_at, datetime.now(UTC))
            )
        await release_trigger_events_held_while_paused(todo.id)

    @staticmethod
    @unit_of_work
    async def _resume(todo: TodoDocument) -> None:
        """Un-pause the todo and re-arm it as one unit: a failed re-arm rolls the un-pause back, so the retry finds it by reason."""
        await todo_repository.update(
            todo.id, user_id=todo.user_id, update=TodoUpdate(pause_reason=None)
        )
        await TrackedTodoService._rearm_resumed(todo)

    @staticmethod
    async def resume_paused_for(user_id: str, reason: DeactivationReason) -> int:
        """Resume the user's tracked todos the system paused for reason; return the count resumed.

        A run due while paused fires now: a tracked todo treats a missed run as
        work still owed, the way the safety net does for a lost job. One that
        cannot resume does not stop the rest; their failures are raised together.
        """
        resumed = 0
        failures: list[Exception] = []
        for todo in await todo_repository.find_paused_for_reason(user_id, reason):
            try:
                await TrackedTodoService._resume(todo)
            except Exception as e:  # the rest of the user's todos must still resume
                log.warning(
                    "tracked_todo.resume_failed",
                    todo_id=todo.id,
                    user_id=user_id,
                    error=str(e),
                    error_type=type(e).__name__,
                )
                failures.append(e)
                continue
            resumed += 1
        log.set(tracked_todos_resumed=resumed, tracked_todos_resume_reason=reason.value)
        if failures:
            raise ExceptionGroup(
                f"{len(failures)} paused tracked todo(s) could not resume", failures
            )
        return resumed

    @staticmethod
    async def archive_tracked_todo(todo_id: str, user_id: str, reason: str) -> bool:
        """Archive a tracked todo by marking it completed by the system, for reason.

        Used by maintenance sweep when a todo expires cleanly (no action needed);
        the completion entry in activity.md carries the reason.
        """
        try:
            return await complete_tracked_todo(
                todo_id, user_id, summary=None, by=TodoCompleter.SYSTEM, reason=reason
            )
        except Exception as e:
            log.warning("tracked_todo.archive_failed", todo_id=todo_id, error=str(e))
            return False


tracked_todo_service = TrackedTodoService()
