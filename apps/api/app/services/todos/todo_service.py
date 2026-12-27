import asyncio
from collections import Counter
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from http import HTTPStatus
import math
from typing import NamedTuple, NoReturn

from app.constants.todos import (
    GAIA_TRACKED_LABEL,
    NO_INBOX_PROJECT_ID,
    ActivityActor,
    TodoActivityEvent,
    TodoCompleter,
)
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.projects import project_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.workflows import workflow_repository
from app.db.unit_of_work import unit_of_work
from app.db.vector.todo_vectors import (
    TodoSearchFilters,
    changes_embedded_text,
    create_todo_content_for_embedding,
    hybrid_search_todos as vector_hybrid_search,
    semantic_search_todos as vector_search,
    store_todo_embedding,
)
from app.models.todo_models import (
    BulkMoveRequest,
    BulkOperationResponse,
    BulkUpdateRequest,
    ExternalRef,
    PaginationMeta,
    PendingApprovalRef,
    Priority,
    ProjectCreate,
    ProjectDocument,
    ProjectResponse,
    ProjectUpdate,
    SearchMode,
    SubTask,
    TodoCounts,
    TodoDayWindow,
    TodoDocument,
    TodoListResponse,
    TodoModel,
    TodoResponse,
    TodoSearchParams,
    TodoStats,
    TodoUpdate,
    TodoUpdateRequest,
    UpdateProjectRequest,
    validate_todo_recurrence,
)
from app.models.trigger_subscription_models import TriggerSubscription
from app.services.analytics_service import capture
from app.services.briefing.errors import refuse_a_missing_brief
from app.services.briefing.held import release_on_tell_me_now
from app.services.conversation_service import delete_todo_conversations
from app.services.gaia_tasks_fs import schedule_gaia_tasks_sync
from app.services.hil.pending import pending_approvals_by_owner
from app.services.todo_activity import ActivityFacts, actor, record_todo_activity
from app.services.todos.errors import (
    ExternalRefReopenedTwiceError,
    ExternalRefTakenError,
    SubtaskNotFoundError,
    SubTodoParentError,
    TodoNotFoundError,
    TrackedLabelChangeError,
    TrackedTodoScheduleError,
    TrackedTodoWorkflowError,
)
from app.services.todos.external_ref_watch import release_watches, watch_external_ref
from app.services.todos.thread_expiry import restart_quiet_week
from app.services.todos.tracked_lifecycle import complete_tracked_todo
from app.services.triggers.subscription_service import teardown_subscriptions
from app.services.user_todos_fs import schedule_user_todos_sync
from app.utils.auth_utils import require_owner
from app.utils.errors import AppError
from app.utils.schedule import InvalidScheduleError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.todos import (
    TodosCreated,
    TodosDeleted,
    TodosToggled,
    TodosUpdated,
)
from shared.py.wide_events import log, spawn_logged_task


async def _get_workflow_categories_for_todos(
    todos: list[TodoDocument], user_id: str
) -> dict[str, list[str]]:
    """Fetch workflow step categories for todos that have linked workflows.

    Returns a dict mapping todo_id -> list of unique tool categories (cross-domain
    read via the workflow repository)."""
    workflow_ids = [todo.workflow_id for todo in todos if todo.workflow_id]
    if not workflow_ids:
        return {}

    workflows = await workflow_repository.find_by_ids_for_user(workflow_ids, user_id)

    workflow_categories: dict[str, list[str]] = {}
    for workflow in workflows:
        categories = list(dict.fromkeys(step.category for step in workflow.steps if step.category))[
            :3
        ]
        workflow_categories[workflow.id] = categories

    result: dict[str, list[str]] = {}
    for todo in todos:
        if todo.workflow_id and todo.workflow_id in workflow_categories:
            result[todo.id] = workflow_categories[todo.workflow_id]
    return result


async def _get_pending_approvals_for_todos(
    todos: list[TodoDocument],
) -> dict[str, PendingApprovalRef]:
    """Oldest approval each todo's run still waits on, for the list/detail jump link."""
    todo_ids = [todo.id for todo in todos if todo.id]
    if not todo_ids:
        return {}
    waiting = await pending_approvals_by_owner("todo", todo_ids)
    return {
        owner: PendingApprovalRef(approval_id=row.approval_id, conversation_id=row.conversation_id)
        for owner, row in waiting.items()
    }


async def todo_responses(user_id: str, todos: list[TodoDocument]) -> list[TodoResponse]:
    """Project todos onto TodoResponse with their workflow categories, approvals and open sub-todos."""
    workflow_categories, pending_approvals, sub_todo_counts = await asyncio.gather(
        _get_workflow_categories_for_todos(todos, user_id),
        _get_pending_approvals_for_todos(todos),
        todo_repository.count_open_sub_todos(user_id, [todo.id for todo in todos]),
    )
    return [
        TodoResponse.from_document(
            todo,
            workflow_categories=workflow_categories.get(todo.id),
            pending_approval=pending_approvals.get(todo.id),
            sub_todo_count=sub_todo_counts.get(todo.id, 0),
        )
        for todo in todos
    ]


def _to_todo_update(updates: TodoUpdateRequest) -> TodoUpdate:
    """Project a partial API update onto the repository's update model.

    None means "not provided" on this API — no field can be cleared through
    it — so None-valued fields are dropped rather than written as nulls, and the
    resulting model's set fields are exactly what will be written.
    """
    return TodoUpdate(**updates.model_dump(exclude_none=True, exclude={"workflow_id"}))


async def _refuse_what_a_tracked_todo_cannot_take(
    todo_id: str, user_id: str, updates: TodoUpdateRequest
) -> None:
    """Refuse, before any write, a tracked-status change, a workflow link, or a bad run schedule.

    A tracked todo created before workflows were removed may still hold a
    workflow_id nothing reads; editing it is not refused. Only a tracked todo's
    recurrence schedules runs, so a plain todo's display recurrence is never checked.
    """
    if updates.workflow_id is None and updates.labels is None and not updates.recurrence:
        return
    existing = await todo_repository.get(todo_id, user_id=user_id)
    if existing is None:
        raise TodoNotFoundError(todo_id)
    tracked = GAIA_TRACKED_LABEL in existing.labels
    if updates.labels is not None and (GAIA_TRACKED_LABEL in updates.labels) != tracked:
        raise TrackedLabelChangeError()
    if updates.workflow_id and tracked:
        raise TrackedTodoWorkflowError()
    if updates.recurrence and tracked:
        _refuse_a_bad_run_schedule(updates.recurrence)


def _refuse_a_bad_run_schedule(recurrence: str) -> None:
    """Hold a tracked todo's recurrence, which schedules its runs, to the recurring-schedule rule."""
    try:
        validate_todo_recurrence(recurrence)
    except InvalidScheduleError as e:
        raise TrackedTodoScheduleError(e) from e


async def require_project(user_id: str, project_id: str) -> ProjectDocument:
    """Return the user's project, or raise ValueError when they have none with that id."""
    project = await project_repository.get(project_id, user_id=user_id)
    if not project:
        raise ValueError(f"Project {project_id} not found")
    return project


async def _refuse_a_bulk_tracked_label_change(
    user_id: str, todo_ids: list[str], labels: list[str]
) -> None:
    """Refuse a bulk labels write that would track a selected todo or untrack one."""
    tracking = GAIA_TRACKED_LABEL in labels
    todos = await todo_repository.find_by_ids(user_id, todo_ids)
    if any((GAIA_TRACKED_LABEL in todo.labels) != tracking for todo in todos):
        raise TrackedLabelChangeError()


async def _refuse_a_bulk_bad_run_schedule(
    user_id: str, todo_ids: list[str], recurrence: str
) -> None:
    """Refuse a bulk recurrence write that would give a selected tracked todo a bad run schedule."""
    todos = await todo_repository.find_by_ids(user_id, todo_ids)
    if any(GAIA_TRACKED_LABEL in todo.labels for todo in todos):
        _refuse_a_bad_run_schedule(recurrence)


async def raise_ref_taken(
    user_id: str, ref: ExternalRef | None, error: AlreadyExistsError
) -> NoReturn:
    """Re-raise the open-ref index's rejection as a conflict naming the open todo holding ref."""
    holder = await todo_repository.find_open_by_external_ref(user_id, ref) if ref else None
    if holder is None:
        raise error
    raise ExternalRefTakenError(holder) from error


async def _refuse_a_reopen_of_a_taken_ref(
    user_id: str, todos: list[TodoDocument]
) -> list[tuple[TodoDocument, ExternalRef]]:
    """Refuse a reopen that would give an outside object a second open todo.

    Returns each completed todo among todos that holds a ref, with that ref.
    """
    reopened = [
        (todo, todo.external_ref)
        for todo in todos
        if todo.completed and todo.external_ref is not None
    ]
    ref_counts = Counter(ref for _, ref in reopened)
    sharing = [todo.id for todo, ref in reopened if ref_counts[ref] > 1]
    if sharing:
        raise ExternalRefReopenedTwiceError(sharing)
    for _, ref in reopened:
        holder = await todo_repository.find_open_by_external_ref(user_id, ref)
        if holder is not None:
            raise ExternalRefTakenError(holder)
    return reopened


async def _refuse_a_reopen_under_a_closed_parent(user_id: str, todo_ids: list[str]) -> None:
    """Refuse reopening a sub-todo whose parent is completed: it would run outside its cascade."""
    children = [
        doc for doc in await todo_repository.find_by_ids(user_id, todo_ids) if doc.parent_todo_id
    ]
    if not children:
        return
    parent_ids = list({child.parent_todo_id for child in children if child.parent_todo_id})
    open_parents = {
        parent.id
        for parent in await todo_repository.find_by_ids(user_id, parent_ids)
        if not parent.completed
    }
    closed = [child.id for child in children if child.parent_todo_id not in open_parents]
    if closed:
        raise SubTodoParentError(
            f"Sub-todo {', '.join(closed)} cannot reopen while its parent is completed; "
            "reopen the parent first."
        )


@asynccontextmanager
async def reopening_todos(
    user_id: str, todo_ids: list[str], *, reopening: bool, by: ActivityFacts
) -> AsyncGenerator[None]:
    """Wrap the write that reopens the completed todos among todo_ids.

    Before it, a ref another open todo holds is refused and each reopened todo's ref is
    watched again, as a completed todo's watch never fires; when the write does not land,
    those watches go and every todo stays completed. Once it lands, each reopened tracked
    todo logs the reopen (detail), is scheduled again and shows as open in canvas search.
    """
    if not reopening:
        yield
        return
    todos = await todo_repository.find_by_ids(user_id, todo_ids)
    added: dict[str, list[TriggerSubscription]] = {}
    try:
        for todo, ref in await _refuse_a_reopen_of_a_taken_ref(user_id, todos):
            added[todo.id] = await watch_external_ref(
                todo.id, user_id, ref, todo.trigger_subscriptions
            )
        yield
    except Exception:
        if added:
            docs = await todo_repository.find_by_ids(user_id, list(added))
            still_completed = {doc.id for doc in docs if doc.completed}
            for todo_id, watches in added.items():
                if todo_id in still_completed:
                    await release_watches(todo_id, user_id, watches)
        raise
    reopened = [todo for todo in todos if todo.completed]
    for todo in reopened:
        await restart_quiet_week(todo, datetime.now(UTC), because="reopened")
    reopened_tracked = [todo.id for todo in reopened if todo.vfs_path]
    for todo_id in reopened_tracked:
        await record_todo_activity(todo_id, user_id, TodoActivityEvent.REOPENED, by)
    if reopened_tracked:
        from app.services.tracked_todo_service import (  # noqa: PLC0415 -- tracked_todo_service imports this module at module level, so a top-level import back would be circular
            tracked_todo_service,
        )

        # Completing ended its schedule; the reopened todo gets its next step back.
        await tracked_todo_service.rearm_reopened(user_id, reopened_tracked)
        schedule_gaia_tasks_sync(user_id)


async def _persist_update(
    todo_id: str, user_id: str, workflow_id: str | None, update: TodoUpdate
) -> TodoDocument | None:
    """Write the update and any workflow link; reopening onto a held ref raises ExternalRefTakenError."""
    if workflow_id is not None and not await todo_repository.link_workflow(
        todo_id, user_id=user_id, workflow_id=workflow_id
    ):
        # The check above passed, so the todo became tracked (or went away) mid-update.
        raise TrackedTodoWorkflowError()
    if not update.model_fields_set:
        # A tracked completion or a workflow link already persisted + invalidated.
        return await todo_repository.get(todo_id, user_id=user_id)
    try:
        return await todo_repository.update(todo_id, user_id=user_id, update=update)
    except AlreadyExistsError as e:
        # Reopening a todo whose outside object another open todo now holds.
        reopened = await todo_repository.get(todo_id, user_id=user_id)
        await raise_ref_taken(user_id, reopened.external_ref if reopened else None, e)


async def with_sub_todos(user_id: str, todo_ids: list[str]) -> list[str]:
    """Add every sub-todo of the given todos: deleting a parent takes its sub-todos with it."""
    children = await todo_repository.find_sub_todos(user_id, todo_ids)
    return list(dict.fromkeys([*todo_ids, *(child.id for child in children)]))


async def _refuse_a_bulk_update(request: BulkUpdateRequest, user_id: str) -> None:
    """Refuse, before any write, a bulk update that may only be made one todo at a time, or no brief carries."""
    await refuse_a_missing_brief(user_id, request.updates.delivery)
    # A bulk update skips the per-todo check that keeps a tracked todo unlinked.
    if request.updates.workflow_id is not None:
        raise AppError(
            message="A workflow is linked one todo at a time, not in bulk",
            status_code=HTTPStatus.BAD_REQUEST,
        )
    if request.updates.labels is not None:
        await _refuse_a_bulk_tracked_label_change(user_id, request.todo_ids, request.updates.labels)
    if request.updates.recurrence:
        await _refuse_a_bulk_bad_run_schedule(user_id, request.todo_ids, request.updates.recurrence)
    if request.updates.project_id is not None:
        await require_project(user_id, request.updates.project_id)


class _TrackedCompletion(NamedTuple):
    """How a bulk completion went for the tracked todos among its ids, and which ids were plain."""

    completed: list[str]
    failed: list[str]
    plain: list[str]
    already_completed: frozenset[str] = frozenset()


async def _complete_tracked_among(user_id: str, todo_ids: list[str]) -> _TrackedCompletion:
    """Complete the tracked todos among todo_ids one by one; one failing does not stop the rest.

    A tracked todo's completion tears down its watches and completes its sub-todos,
    which a bulk update cannot do.
    """
    tracked_docs = [
        doc for doc in await todo_repository.find_by_ids(user_id, todo_ids) if doc.vfs_path
    ]
    tracked = {doc.id for doc in tracked_docs}
    completion = _TrackedCompletion(
        completed=[],
        failed=[],
        plain=[todo_id for todo_id in todo_ids if todo_id not in tracked],
        already_completed=frozenset(doc.id for doc in tracked_docs if doc.completed),
    )
    for todo_id in (todo_id for todo_id in todo_ids if todo_id in tracked):
        try:
            await complete_tracked_todo(
                todo_id, user_id, summary="Completed via bulk operation", by=TodoCompleter.USER
            )
        except Exception as e:
            # Reported per todo in the response; the todos already completed keep their completion.
            log.error(
                "todo.bulk_tracked_complete_failed",
                todo_id=todo_id,
                error=str(e),
                error_type=type(e).__name__,
            )
            completion.failed.append(todo_id)
        else:
            completion.completed.append(todo_id)
    return completion


def _stamp_users_completion(update: TodoUpdate) -> None:
    """Stamp when the user completed the todo and that they did; reopening clears both."""
    if update.completed is None:
        return
    update.completed_at = datetime.now(UTC) if update.completed else None
    update.completed_by = TodoCompleter.USER if update.completed else None


def _capture_bulk_update(
    user_id: str, update: TodoUpdate, succeeded: list[str], already_completed: frozenset[str]
) -> None:
    """Capture a bulk update for the todos it changed; a bulk that changed none captures nothing.

    An already-completed todo is a no-op only when completion was all the update asked for.
    """
    if _drop_completion_fields(update).model_fields_set:
        already_completed = frozenset()
    written = sum(1 for todo_id in succeeded if todo_id not in already_completed)
    if not written:
        return
    # As in the single update: a completion either way is a toggle, anything else an edit.
    capture(
        UserId(user_id),
        TodosToggled(completed=update.completed, bulk_count=written)
        if update.completed is not None
        else TodosUpdated(bulk_count=written),
    )


def _drop_completion_fields(update: TodoUpdate) -> TodoUpdate:
    """Rebuild update without the completion fields.

    A TodoUpdate writes exactly the fields that are *set* on it, and a field
    cannot be un-set in place, so dropping one means rebuilding from the rest.
    """
    return TodoUpdate(
        **update.model_dump(
            exclude_unset=True, exclude={"completed", "completed_at", "completed_by"}
        )
    )


async def _complete_if_tracked(todo_id: str, user_id: str, update: TodoUpdate) -> TodoUpdate:
    """Complete a tracked todo, then return update without its completion fields.

    Completion archives the canvas and sets the completion fields itself, so they are
    stripped here and the update neither re-trips the guard nor clobbers vfs_path.
    """
    existing = await todo_repository.get(todo_id, user_id=user_id)
    if not (existing and existing.vfs_path):
        return update
    try:
        await complete_tracked_todo(todo_id, user_id, summary=None, by=TodoCompleter.USER)
    except Exception as e:
        log.warning("tracked_todo.ui_complete_failed", todo_id=todo_id, error=str(e))
    return _drop_completion_fields(update)


async def _index_todo_background(todo: TodoDocument, *, event_name: str) -> None:
    """Embed one todo off the request hot path; failures are logged and repaired by catch-up."""
    try:
        await store_todo_embedding(todo)
    except Exception as e:
        log.warning(event_name, todo_id=todo.id, error=str(e))


async def _reindex_after_bulk_update(user_id: str, todo_ids: list[str], update: TodoUpdate) -> None:
    """Embed the todos a bulk edit changed the text of in the background; failures are logged."""
    if not changes_embedded_text(update):
        return

    async def _run() -> None:
        try:
            updated_todos = await todo_repository.find_by_ids(user_id, todo_ids)
            await asyncio.gather(
                *(store_todo_embedding(t) for t in updated_todos),
                return_exceptions=True,
            )
        except Exception as e:
            log.warning("todo.bulk_index_update_failed", error=str(e))

    spawn_logged_task("todo_bulk_reindex", _run())


class TodoService:
    """Persistence + caching live in the todos/projects repositories; this layer holds orchestration only."""

    @staticmethod
    async def _get_inbox_id(user_id: str) -> str:
        """Resolve (creating on first use) the user's default Inbox project id."""
        inbox = await project_repository.get_or_create_inbox(user_id)
        return inbox.id

    # CRUD Operations
    @classmethod
    async def create_todo(
        cls,
        todo: TodoModel,
        user_id: str,
        *,
        external_ref: ExternalRef | None = None,
        parent_todo_id: str | None = None,
    ) -> TodoResponse:
        """Create a new todo with automatic inbox assignment.

        parent_todo_id must already be validated (tracked_todo_service does it).
        Raises ExternalRefTakenError when another open todo already holds external_ref.
        """
        log.set(
            component="todo_service",
            operation="create_todo",
            user_id=user_id,
            todo={
                "title": todo.title,
                "project_id": todo.project_id,
                "priority": str(todo.priority) if todo.priority else None,
                "has_due_date": todo.due_date is not None,
                "is_completed": False,
                "user_id": user_id,
            },
        )
        if GAIA_TRACKED_LABEL in todo.labels and todo.workflow_id:
            raise TrackedTodoWorkflowError()
        # Every creator (route, tool, worker) lands here, so none can save a todo for a non-user.
        await require_owner(user_id)
        # Whether the caller filed the todo into a project themselves — read
        # before the Inbox default below makes project_id unconditionally set.
        project_chosen = todo.project_id is not None
        if not todo.project_id:
            todo.project_id = await cls._get_inbox_id(user_id)
        else:
            await require_project(user_id, todo.project_id)

        document = TodoDocument(
            user_id=user_id,
            title=todo.title,
            description=todo.description,
            labels=todo.labels,
            due_date=todo.due_date,
            due_date_timezone=todo.due_date_timezone,
            priority=todo.priority,
            project_id=todo.project_id,
            completed=False,
            subtasks=todo.subtasks,
            workflow_id=todo.workflow_id,
            vfs_path=todo.vfs_path,
            scheduled_at=todo.scheduled_at,
            recurrence=todo.recurrence,
            gaia_retry_count=todo.gaia_retry_count,
            expires_at=todo.expires_at,
            references=todo.references,
            delivery=todo.delivery,
            reads_only_from_apps=todo.reads_only_from_apps,
            external_ref=external_ref,
            parent_todo_id=parent_todo_id,
        )
        try:
            created = await todo_repository.create(document)
        except AlreadyExistsError as e:
            # The open-ref unique index turned this insert away: the loser reads the winner.
            await raise_ref_taken(user_id, external_ref, e)

        # Index for search off the request hot path (matching schedule_user_todos_sync).
        spawn_logged_task(
            "todo_index", _index_todo_background(created, event_name="todo.index_failed")
        )

        schedule_user_todos_sync(user_id)
        capture(
            UserId(user_id),
            TodosCreated(
                priority=created.priority.value,
                has_due_date=created.due_date is not None,
                has_description=bool(created.description),
                labels_count=len(created.labels),
                subtasks_count=len(created.subtasks),
                has_project=project_chosen,
                is_sub_todo=created.parent_todo_id is not None,
            ),
        )
        return TodoResponse.from_document(created)

    @classmethod
    async def get_todo(cls, todo_id: str, user_id: str) -> TodoResponse:
        """Get a single todo by ID."""
        log.set(component="todo_service", operation="get_todo", user_id=user_id, todo_id=todo_id)
        todo = await todo_repository.get(todo_id, user_id=user_id)
        if not todo:
            raise TodoNotFoundError(todo_id)

        (response,) = await todo_responses(user_id, [todo])
        return response

    @classmethod
    async def list_todos(cls, user_id: str, params: TodoSearchParams) -> TodoListResponse:
        """List todos with filtering, pagination, and optional stats."""
        # Semantic / hybrid search is a vector concern handled separately.
        if params.q and params.mode in [SearchMode.SEMANTIC, SearchMode.HYBRID]:
            if not params.parent_todo_id:
                return await cls._search_todos(user_id, params)
            # Embeddings carry no parent id, so one parent's sub-todos are searched by text.
            params = params.model_copy(update={"mode": SearchMode.TEXT})

        inbox_project_id = await cls._get_inbox_id(user_id) if params.defaults_to_inbox else None
        page = await todo_repository.list_page(
            user_id=user_id, params=params, inbox_project_id=inbox_project_id
        )

        data = await todo_responses(user_id, page.items)
        pages = math.ceil(page.total / params.per_page) if params.per_page else 0
        meta = PaginationMeta(
            total=page.total,
            page=params.page,
            per_page=params.per_page,
            pages=pages,
            has_next=params.page < pages,
            has_prev=params.page > 1,
        )
        response = TodoListResponse(data=data, meta=meta)
        if params.include_stats:
            response.stats = await todo_repository.compute_stats(
                user_id=user_id, window=params.required_day_window
            )
        return response

    @classmethod
    async def update_todo(
        cls, todo_id: str, updates: TodoUpdateRequest, user_id: str
    ) -> TodoResponse:
        log.set(
            component="todo_service",
            operation="update_todo",
            user_id=user_id,
            todo={
                "id": todo_id,
                "user_id": user_id,
                "is_completed": updates.completed if updates.completed is not None else None,
                "priority": str(updates.priority) if updates.priority is not None else None,
            },
        )
        update = _to_todo_update(updates)
        await refuse_a_missing_brief(user_id, updates.delivery)
        await _refuse_what_a_tracked_todo_cannot_take(todo_id, user_id, updates)

        if update.project_id is not None:
            await require_project(user_id, update.project_id)

        _stamp_users_completion(update)
        if update.completed is True:
            update = await _complete_if_tracked(todo_id, user_id, update)

        if update.title is not None:
            # A tracked todo's chat carries its title, as its tab and header name it. First,
            # so a failure here saves nothing rather than half a rename.
            await conversation_repository.retitle_todo_chats(user_id, [todo_id], update.title)

        reopening = update.completed is False
        if reopening:
            await _refuse_a_reopen_under_a_closed_parent(user_id, [todo_id])
        async with reopening_todos(
            user_id, [todo_id], reopening=reopening, by=actor(ActivityActor.USER)
        ):
            updated = await _persist_update(todo_id, user_id, updates.workflow_id, update)
        if reopening and updated:
            # The reopen's re-arm and a mail thread's restarted quiet week wrote after the update above.
            updated = await todo_repository.get(todo_id, user_id=user_id)

        if not updated:
            raise TodoNotFoundError(todo_id)

        if changes_embedded_text(update):
            spawn_logged_task(
                "todo_index_update",
                _index_todo_background(updated, event_name="todo.index_update_failed"),
            )

        schedule_user_todos_sync(user_id)
        await release_on_tell_me_now(user_id, [todo_id], updates.delivery)
        if updates.completed is not None:
            # Toggle semantics: fires for both completing and un-completing,
            # tracked or plain.
            capture(
                UserId(user_id),
                TodosToggled(
                    completed=updates.completed,
                    todo_id=todo_id,
                    priority=updated.priority.value,
                    has_due_date=updated.due_date is not None,
                ),
            )
        elif update.model_fields_set:
            capture(
                UserId(user_id),
                TodosUpdated(
                    changed_field_count=len(update.model_fields_set),
                    changed_fields=sorted(update.model_fields_set),
                    todo_id=todo_id,
                    priority=updated.priority.value,
                    has_due_date=updated.due_date is not None,
                    has_subtasks=bool(updated.subtasks),
                ),
            )
        (response,) = await todo_responses(user_id, [updated])
        return response

    @classmethod
    async def delete_todo(cls, todo_id: str, user_id: str) -> None:
        log.set(component="todo_service", operation="delete_todo", user_id=user_id, todo_id=todo_id)
        doc = await todo_repository.get(todo_id, user_id=user_id)
        if not doc:
            raise TodoNotFoundError(todo_id)

        # A sub-todo does not outlive its parent; each goes through this same path.
        for child in await todo_repository.find_sub_todos(user_id, [todo_id]):
            await cls.delete_todo(child.id, user_id)

        # Unregister before the document goes: once it is deleted nothing names
        # the Composio trigger any more, so the registration would leak forever.
        if doc.trigger_subscriptions:
            await teardown_subscriptions(todo_id, user_id, reason="deleted")

        # Before the todo: a failed chat delete keeps the todo, so a retry deletes both.
        await delete_todo_conversations(user_id, [todo_id])
        # The todo's search and canvas vectors go with it (ON DELETE CASCADE).
        if not await todo_repository.delete(todo_id, user_id=user_id):
            raise TodoNotFoundError(todo_id)

        schedule_user_todos_sync(user_id)
        capture(UserId(user_id), TodosDeleted(todo_id=todo_id))

    # Bulk Operations
    @classmethod
    async def bulk_update_todos(
        cls, request: BulkUpdateRequest, user_id: str
    ) -> BulkOperationResponse:
        """Bulk update multiple todos."""
        await _refuse_a_bulk_update(request, user_id)
        reopening = request.updates.completed is False
        update = _to_todo_update(request.updates)
        _stamp_users_completion(update)
        if not update.model_fields_set:
            return BulkOperationResponse(
                success=[], failed=[], total=len(request.todo_ids), message="No updates provided"
            )

        if update.title is not None:
            # As in the single update: the chats first, so a failure renames nothing.
            await conversation_repository.retitle_todo_chats(
                user_id, request.todo_ids, update.title
            )

        completion = _TrackedCompletion(completed=[], failed=[], plain=request.todo_ids)
        if update.completed is True:
            completion = await _complete_tracked_among(user_id, request.todo_ids)
            other_fields = _drop_completion_fields(update)
            if completion.completed and other_fields.model_fields_set:
                await todo_repository.bulk_update(user_id, completion.completed, other_fields)
        completed_tracked, plain_ids = completion.completed, completion.plain

        succeeded = list(completed_tracked)
        if plain_ids:
            if reopening:
                await _refuse_a_reopen_under_a_closed_parent(user_id, plain_ids)
            async with reopening_todos(
                user_id, plain_ids, reopening=reopening, by=actor(ActivityActor.USER)
            ):
                try:
                    modified = await todo_repository.bulk_update(user_id, plain_ids, update)
                except AlreadyExistsError:
                    # A create or reopen took a ref after the check above; the writes before it landed.
                    if reopening:
                        await _refuse_a_reopen_of_a_taken_ref(
                            user_id, await todo_repository.find_by_ids(user_id, request.todo_ids)
                        )
                    raise
            succeeded.extend(plain_ids[:modified])

        if succeeded:
            await _reindex_after_bulk_update(user_id, request.todo_ids, update)
            schedule_user_todos_sync(user_id)
            await release_on_tell_me_now(user_id, succeeded, request.updates.delivery)
            _capture_bulk_update(user_id, update, succeeded, completion.already_completed)

        return BulkOperationResponse(
            success=succeeded,
            failed=completion.failed,
            total=len(request.todo_ids),
            message=f"Updated {len(succeeded)} todos",
        )

    @classmethod
    async def bulk_delete_todos(cls, todo_ids: list[str], user_id: str) -> BulkOperationResponse:
        """Bulk delete multiple todos, and the sub-todos of any parent among them."""
        requested = list(todo_ids)
        todo_ids = await with_sub_todos(user_id, todo_ids)
        todos_to_delete = await todo_repository.find_by_ids(user_id, todo_ids)

        # As in the single delete: unregister while the documents still name their triggers.
        for doc in todos_to_delete:
            if doc.trigger_subscriptions:
                await teardown_subscriptions(doc.id, user_id, reason="bulk_deleted")

        # As in the single delete: chats first, so a failure keeps their todos.
        await delete_todo_conversations(user_id, [todo.id for todo in todos_to_delete])
        deleted = await todo_repository.bulk_delete(user_id, todo_ids)

        if deleted > 0:
            schedule_user_todos_sync(user_id)
            capture(UserId(user_id), TodosDeleted(count=deleted))

        # What was found is what was deleted: the delete is scoped to the same
        # user's ids. A requested id that matched nothing is a failure to report,
        # never folded into success (it once was, so a miscopied id read as deleted).
        found = {doc.id for doc in todos_to_delete}
        return BulkOperationResponse(
            success=[todo_id for todo_id in todo_ids if todo_id in found],
            failed=[todo_id for todo_id in requested if todo_id not in found],
            total=len(requested),
            message=f"Deleted {deleted} todos",
        )

    @classmethod
    async def bulk_move_todos(cls, request: BulkMoveRequest, user_id: str) -> BulkOperationResponse:
        """Bulk move todos to another project."""
        await require_project(user_id, request.project_id)

        modified = await todo_repository.bulk_update(
            user_id, request.todo_ids, TodoUpdate(project_id=request.project_id)
        )
        if modified:
            schedule_user_todos_sync(user_id)

        return BulkOperationResponse(
            success=request.todo_ids if modified > 0 else [],
            failed=[],
            total=len(request.todo_ids),
            message=f"Moved {modified} todos",
        )

    # Search Operations
    @classmethod
    async def _search_todos(cls, user_id: str, params: TodoSearchParams) -> TodoListResponse:
        """Perform semantic or hybrid search."""
        if not params.q:
            return TodoListResponse(
                data=[],
                meta=PaginationMeta(
                    total=0,
                    page=params.page,
                    per_page=params.per_page,
                    pages=0,
                    has_next=False,
                    has_prev=False,
                ),
            )

        filters = TodoSearchFilters(
            completed=params.completed,
            priority=params.priority.value if params.priority else None,
            project_id=params.project_id,
        )
        if params.mode == SearchMode.SEMANTIC:
            results = await vector_search(
                query=params.q,
                user_id=user_id,
                top_k=params.per_page * params.page,
                filters=filters,
            )
        else:  # HYBRID
            results = await vector_hybrid_search(
                query=params.q,
                user_id=user_id,
                top_k=params.per_page * params.page,
                semantic_weight=0.7,
                filters=filters,
            )

        total = len(results)
        start = (params.page - 1) * params.per_page
        paginated_results = results[start : start + params.per_page]
        pages = math.ceil(total / params.per_page)
        meta = PaginationMeta(
            total=total,
            page=params.page,
            per_page=params.per_page,
            pages=pages,
            has_next=params.page < pages,
            has_prev=params.page > 1,
        )
        response = TodoListResponse(data=paginated_results, meta=meta)
        if params.include_stats:
            response.stats = await todo_repository.compute_stats(
                user_id=user_id, window=params.required_day_window
            )
        return response


# Project Operations (kept separate as they're less complex)
class ProjectService:
    """Service for project operations."""

    @staticmethod
    @unit_of_work
    async def create_project(project: ProjectCreate, user_id: str) -> ProjectResponse:
        log.set(
            component="todo_service",
            operation="create_project",
            user_id=user_id,
            project_name=project.name,
        )
        await project_repository.get_or_create_inbox(user_id)
        created = await project_repository.create(
            ProjectDocument(
                user_id=user_id,
                name=project.name,
                description=project.description,
                color=project.color,
            )
        )
        todo_count = await todo_repository.count_in_project(user_id, created.id)
        return ProjectResponse.from_document(created, todo_count=todo_count)

    @staticmethod
    async def list_projects(user_id: str) -> list[ProjectResponse]:
        """List all projects with todo counts."""
        await project_repository.get_or_create_inbox(user_id)  # ensure inbox exists
        projects = await project_repository.list_with_counts(user_id=user_id)
        return [ProjectResponse.from_document(project) for project in projects]

    @staticmethod
    async def update_project(
        project_id: str, updates: UpdateProjectRequest, user_id: str
    ) -> ProjectResponse:
        log.set(
            component="todo_service",
            operation="update_project",
            user_id=user_id,
            project_id=project_id,
        )
        existing = await require_project(user_id, project_id)
        if existing.is_default:
            raise ValueError("Cannot update default Inbox project")

        update_fields = {k: v for k, v in updates.model_dump().items() if v is not None}
        updated = await project_repository.update(
            project_id, user_id=user_id, update=ProjectUpdate(**update_fields)
        )
        if not updated:
            raise ValueError(f"Project {project_id} not found")

        todo_count = await todo_repository.count_in_project(user_id, project_id)
        return ProjectResponse.from_document(updated, todo_count=todo_count)

    @staticmethod
    @unit_of_work
    async def delete_project(project_id: str, user_id: str) -> None:
        """Delete a project and move its todos to inbox."""
        log.set(
            component="todo_service",
            operation="delete_project",
            user_id=user_id,
            project_id=project_id,
        )
        project = await require_project(user_id, project_id)
        if project.is_default:
            raise ValueError("Cannot delete default Inbox project")

        inbox = await project_repository.get_or_create_inbox(user_id)
        await todo_repository.move_todos_to_project(user_id, project_id, inbox.id)
        await project_repository.delete(project_id, user_id=user_id)


# Compatibility functions for old API
async def get_todo(todo_id: str, user_id: str) -> TodoResponse:
    """Compatibility wrapper for old get_todo function."""
    return await TodoService.get_todo(todo_id, user_id)


async def get_all_todos(
    user_id: str,
    project_id: str | None = None,
    completed: bool | None = None,
    priority: Priority | None = None,
    has_due_date: bool | None = None,
    overdue: bool | None = None,
    day_window: TodoDayWindow | None = None,
    skip: int = 0,
    limit: int = 50,
) -> list[TodoResponse]:
    """Compatibility wrapper for old get_all_todos function; overdue needs day_window."""

    params = TodoSearchParams(
        q=None,
        mode=SearchMode.TEXT,
        project_id=project_id,
        completed=completed,
        priority=priority,
        has_due_date=has_due_date,
        overdue=overdue,
        day_window=day_window,
        page=(skip // limit) + 1 if limit > 0 else 1,
        per_page=limit,
        include_stats=False,
    )

    response = await TodoService.list_todos(user_id, params)
    return response.data


async def add_subtask(todo_id: str, title: str, user_id: str) -> TodoResponse:
    """Append one subtask to a todo."""
    return await _after_subtask_write(
        await todo_repository.add_subtask(todo_id, user_id=user_id, subtask=SubTask(title=title)),
        todo_id,
        user_id,
        reworded=True,
    )


async def edit_subtask(
    todo_id: str, subtask_id: str, user_id: str, *, title: str | None, completed: bool | None
) -> TodoResponse:
    """Change one subtask's title, completion or both."""
    todo = await todo_repository.set_subtask_fields(
        todo_id, user_id=user_id, subtask_id=subtask_id, title=title, completed=completed
    )
    if todo is not None and all(subtask.id != subtask_id for subtask in todo.subtasks):
        raise SubtaskNotFoundError(subtask_id)
    return await _after_subtask_write(todo, todo_id, user_id, reworded=title is not None)


async def remove_subtask(todo_id: str, subtask_id: str, user_id: str) -> TodoResponse:
    """Remove one subtask from a todo."""
    todo = await todo_repository.remove_subtask(todo_id, user_id=user_id, subtask_id=subtask_id)
    if todo is None and await todo_repository.get(todo_id, user_id=user_id) is not None:
        raise SubtaskNotFoundError(subtask_id)
    return await _after_subtask_write(todo, todo_id, user_id, reworded=True)


async def _refresh_search(todo: TodoDocument) -> None:
    """Store the todo's search row until it says what the todo holds: refreshes overlap, and the last to finish wins."""
    latest: TodoDocument | None = todo
    stored: str | None = None  # pragma: no mutate -- no todo's text is empty, so "" reads the same
    while latest is not None and (text := create_todo_content_for_embedding(latest)) != stored:
        if not await store_todo_embedding(latest):
            return
        stored = text
        latest = await todo_repository.get(todo.id, user_id=todo.user_id)


async def _after_subtask_write(
    todo: TodoDocument | None, todo_id: str, user_id: str, *, reworded: bool
) -> TodoResponse:
    """Do what every todo edit owes once a subtask's own row is written, and return the todo."""
    if todo is None:
        raise TodoNotFoundError(todo_id)
    if reworded:
        # In the background: the item is saved, and nobody adding one should wait on search.
        spawn_logged_task("todo_search_refresh", _refresh_search(todo))
    schedule_user_todos_sync(user_id)
    capture(UserId(user_id), TodosUpdated(is_subtask=True))
    (response,) = await todo_responses(user_id, [todo])
    return response


async def update_todo(todo_id: str, updates: TodoUpdateRequest, user_id: str) -> TodoResponse:
    """Compatibility wrapper for old update_todo function."""
    return await TodoService.update_todo(todo_id, updates, user_id)


async def delete_todo(todo_id: str, user_id: str) -> None:
    """Compatibility wrapper for old delete_todo function."""
    await TodoService.delete_todo(todo_id, user_id)


async def create_project(project: ProjectCreate, user_id: str) -> ProjectResponse:
    """Compatibility wrapper for old create_project function."""
    return await ProjectService.create_project(project, user_id)


async def get_all_projects(user_id: str) -> list[ProjectResponse]:
    """Compatibility wrapper for old get_all_projects function."""
    return await ProjectService.list_projects(user_id)


async def update_project(
    project_id: str, updates: UpdateProjectRequest, user_id: str
) -> ProjectResponse:
    """Compatibility wrapper for old update_project function."""
    return await ProjectService.update_project(project_id, updates, user_id)


async def delete_project(project_id: str, user_id: str) -> None:
    """Compatibility wrapper for old delete_project function."""
    await ProjectService.delete_project(project_id, user_id)


async def search_todos(
    query: str,
    user_id: str,
    completed: bool | None = None,
    priority: Priority | None = None,
    project_id: str | None = None,
) -> list[TodoResponse]:
    """Compatibility wrapper for old search_todos function."""
    params = TodoSearchParams(
        q=query,
        mode=SearchMode.TEXT,
        project_id=project_id,
        completed=completed,
        priority=priority,
        page=1,
        per_page=100,
        include_stats=False,
    )

    response = await TodoService.list_todos(user_id, params)
    return response.data


async def get_todos_by_date_range(
    user_id: str, start_date: datetime, end_date: datetime
) -> list[TodoResponse]:
    """Get todos within a date range."""
    params = TodoSearchParams(
        q=None,
        mode=SearchMode.TEXT,
        due_date_start=start_date,
        due_date_end=end_date,
        completed=False,
        page=1,
        per_page=100,
        include_stats=False,
    )

    response = await TodoService.list_todos(user_id, params)
    return response.data


async def get_todos_by_label(user_id: str, label: str) -> list[TodoResponse]:
    """Get all todos that have a specific label."""
    params = TodoSearchParams(
        q=None,
        mode=SearchMode.TEXT,
        labels=[label],
        page=1,
        per_page=100,
        include_stats=False,
    )

    response = await TodoService.list_todos(user_id, params)
    return response.data


async def semantic_search_todos(
    query: str,
    user_id: str,
    limit: int = 20,
    project_id: str | None = None,
    completed: bool | None = None,
    priority: Priority | None = None,
) -> list[TodoResponse]:
    """Perform semantic search on todos."""
    params = TodoSearchParams(
        q=query,
        mode=SearchMode.SEMANTIC,
        project_id=project_id,
        completed=completed,
        priority=priority,
        page=1,
        per_page=limit,
        include_stats=False,
    )

    response = await TodoService.list_todos(user_id, params)
    return response.data


async def user_todo_counts(user_id: str, window: TodoDayWindow) -> TodoCounts:
    """Return the user's dashboard counts on their todo day; inbox counts 0 before an inbox exists."""
    inbox = await project_repository.get_default_inbox(user_id)
    return await todo_repository.compute_counts(
        user_id=user_id,
        inbox_project_id=inbox.id if inbox else NO_INBOX_PROJECT_ID,
        window=window,
    )


def project_completion(stats: TodoStats) -> dict[str, int]:
    """Return each project's completed share of its todos as a whole percent, by project id."""
    return {
        project_id: round((total - stats.pending_by_project.get(project_id, 0)) / total * 100)
        for project_id, total in stats.by_project.items()
        if total > 0
    }
