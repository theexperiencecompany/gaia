"""Unit tests for the todo service layer.

Persistence and caching now live in the todos/projects repositories (exercised
by the contract suite in tests/contracts). These tests mock the repository
singletons and verify the *service orchestration*: inbox assignment, workflow
queueing, search indexing, tracked-todo completion routing, response mapping,
and the ProjectService guards.
"""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch
import uuid

from fastapi import HTTPException
from pydantic import ValidationError
import pytest
import time_machine

from app.constants.todos import (
    GAIA_TRACKED_LABEL,
    NO_INBOX_PROJECT_ID,
    TodoActivityEvent,
    TodoCompleter,
)
from app.constants.triggers import GMAIL_EMAIL_SENT_TRIGGER_NAME, GMAIL_NEW_MESSAGE_TRIGGER_NAME
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.errors import AlreadyExistsError, RepositoryError
from app.db.vector.todo_vectors import TodoSearchFilters
from app.models.todo_models import (
    BulkMoveRequest,
    BulkUpdateRequest,
    ExternalRef,
    ExternalRefSource,
    PendingApprovalRef,
    Priority,
    ProjectCreate,
    ProjectDocument,
    ProjectWithCount,
    SearchMode,
    TodoCounts,
    TodoDayWindow,
    TodoDocument,
    TodoModel,
    TodoPage,
    TodoResponse,
    TodoSearchParams,
    TodoStats,
    TodoUpdate,
    TodoUpdateRequest,
    UpdateProjectRequest,
)
from app.models.trigger_subscription_models import (
    ConditionOperator,
    SubscriptionAction,
    SubscriptionCondition,
    SubscriptionResolution,
    TriggerSubscription,
)
from app.services.todos.errors import (
    ExternalRefReopenedTwiceError,
    ExternalRefTakenError,
    SubtaskNotFoundError,
    SubTodoParentError,
    TodoNotFoundError,
    TrackedLabelChangeError,
    TrackedTodoWorkflowError,
)
from app.services.todos.todo_bulk_service import (
    bulk_complete_todos,
    bulk_delete_todos as bulk_service_delete_todos,
    bulk_move_todos as bulk_service_move_todos,
)
from app.services.todos.todo_service import (
    ProjectService,
    TodoService,
    _get_workflow_categories_for_todos,
    add_subtask,
    create_project,
    delete_project,
    edit_subtask,
    get_all_projects,
    get_all_todos,
    get_todo,
    project_completion,
    remove_subtask,
    require_project,
    update_project,
    user_todo_counts,
)
from app.services.triggers.subscription_service import SubscriptionError
from app.utils import auth_utils
from app.utils.errors import AppError
from app.utils.timezone import Timezone
from shared.py.analytics import UserId
from shared.py.analytics.catalog.todos import (
    TodosCreated,
    TodosDeleted,
    TodosToggled,
    TodosUpdated,
)
from shared.py.ids import new_object_id
from tests._harness.waits import quiet
from tests.helpers import UNKNOWN_USER_ID, captured_wide_event, last_await, unchecked, users_get

#: An owner id that names no GAIA user.
NOT_A_USER_ID = "system"

FAKE_USER_ID = "507f1f77bcf86cd799439011"
FAKE_TODO_ID = new_object_id()
FAKE_PROJECT_ID = new_object_id()
FAKE_INBOX_ID = new_object_id()
_WINDOW = TodoDayWindow.for_timezone(
    Timezone.parse("Asia/Kolkata"), datetime(2026, 11, 17, 19, 30, tzinfo=UTC)
)
NOW = datetime.now(UTC)
_PARENT = new_object_id()
_CHILD = new_object_id()
_COMPLETED_AT = datetime(2026, 3, 4, 9, 30, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _no_analytics():
    """Neutralize analytics captures for tests not asserting on them.

    capture resolves the PostHog provider at call time, which is not
    registered in this test module's import chain — capture-specific tests
    patch the call explicitly and assert on it.
    """
    with patch("app.services.todos.todo_service.capture"):
        yield


@pytest.fixture(autouse=True)
def todo_chats() -> Iterator[AsyncMock]:
    """Record the deletes of deleted todos' chats instead of reaching Postgres for them."""
    with patch(
        "app.services.todos.todo_service.delete_todo_conversations", new=AsyncMock()
    ) as deleted:
        yield deleted


@pytest.fixture(autouse=True)
def retitled_chats() -> Iterator[AsyncMock]:
    """Record the retitles of renamed todos' chats instead of reaching Postgres for them."""
    with patch(
        "app.services.todos.todo_service.conversation_repository.retitle_todo_chats",
        new=AsyncMock(),
    ) as retitled:
        yield retitled


@pytest.fixture(autouse=True)
def _owners_are_users():
    """Answer the owner check the way the real users repository does."""
    with patch("app.utils.auth_utils.user_repository.get", new=users_get):
        yield


@pytest.fixture(autouse=True)
def _no_pending_approvals():
    """Neutralize the cross-domain ledger read; no live approvals by default."""
    with patch(
        "app.services.todos.todo_service.pending_approvals_by_owner",
        new=AsyncMock(return_value={}),
    ):
        yield


def _make_todo_doc(
    *,
    todo_id: str | None = None,
    user_id: str = FAKE_USER_ID,
    title: str = "Test Todo",
    completed: bool = False,
    project_id: str | None = None,
    priority: str = "none",
    labels: list[str] | None = None,
    subtasks: list[dict] | None = None,
    workflow_id: str | None = None,
    vfs_path: str | None = None,
    parent_todo_id: str | None = None,
) -> TodoDocument:
    return TodoDocument.model_validate(
        {
            "id": todo_id or new_object_id(),
            "user_id": user_id,
            "title": title,
            "description": f"Description for {title}",
            "completed": completed,
            "completed_at": NOW if completed else None,
            "project_id": project_id or FAKE_PROJECT_ID,
            "priority": priority,
            "labels": labels or [],
            "subtasks": subtasks or [],
            "workflow_id": workflow_id,
            "vfs_path": vfs_path,
            "parent_todo_id": parent_todo_id,
            "created_at": NOW,
            "updated_at": NOW,
        }
    )


def _make_project_doc(
    project_id: str | None = None,
    user_id: str = FAKE_USER_ID,
    name: str = "My Project",
    is_default: bool = False,
    color: str = "#FF0000",
    todo_count: int | None = None,
) -> ProjectDocument:
    data = {
        "id": project_id or new_object_id(),
        "user_id": user_id,
        "name": name,
        "description": f"Description for {name}",
        "color": color,
        "is_default": is_default,
        "created_at": NOW,
        "updated_at": NOW,
    }
    if todo_count is not None:
        return ProjectWithCount.model_validate({**data, "todo_count": todo_count})
    return ProjectDocument.model_validate(data)


@pytest.fixture
def mock_todo_repo():
    with (
        patch("app.services.todos.todo_service.todo_repository") as repo,
        patch("app.services.todos.thread_expiry.todo_repository", repo),
        patch(
            "app.services.todos.thread_expiry.record_todo_activity", new_callable=AsyncMock
        ) as thread_activity,
    ):
        repo.thread_activity = thread_activity
        repo.create = AsyncMock()
        repo.get = AsyncMock(return_value=None)
        repo.update = AsyncMock(return_value=None)
        repo.link_workflow = AsyncMock(return_value=None)
        repo.delete = AsyncMock(return_value=True)
        repo.list_page = AsyncMock()
        repo.compute_stats = AsyncMock(return_value=TodoStats())
        repo.count_in_project = AsyncMock(return_value=0)
        repo.find_by_ids = AsyncMock(return_value=[])
        repo.bulk_update = AsyncMock(return_value=0)
        repo.bulk_delete = AsyncMock(return_value=0)
        repo.move_todos_to_project = AsyncMock(return_value=0)
        repo.find_sub_todos = AsyncMock(return_value=[])
        repo.count_open_sub_todos = AsyncMock(return_value={})
        yield repo


@pytest.fixture
def mock_project_repo():
    with patch("app.services.todos.todo_service.project_repository") as repo:
        inbox = _make_project_doc(project_id=FAKE_INBOX_ID, name="Inbox", is_default=True)
        repo.get = AsyncMock(return_value=None)
        repo.get_or_create_inbox = AsyncMock(return_value=inbox)
        repo.get_default_inbox = AsyncMock(return_value=inbox)
        repo.create = AsyncMock()
        repo.update = AsyncMock(return_value=None)
        repo.delete = AsyncMock(return_value=True)
        repo.list_with_counts = AsyncMock(return_value=[])
        yield repo


@pytest.fixture
def mock_workflow_repo():
    """Patch the cross-domain workflow repository read the todo enrichment uses."""
    with patch(
        "app.services.todos.todo_service.workflow_repository.find_by_ids_for_user",
        new_callable=AsyncMock,
        return_value=[],
    ) as m:
        yield m


def _workflow_doc(wf_id: str, categories: list[str]):
    from app.models.workflow_models import (
        TriggerConfig,
        TriggerType,
        WorkflowDocument,
        WorkflowStep,
    )

    return WorkflowDocument(
        delivery=WorkflowDelivery.NOW,
        id=wf_id,
        user_id=FAKE_USER_ID,
        title="wf",
        prompt="148de9c5a7a44d19e56cd9ae",
        steps=[
            WorkflowStep(title=f"s{i}", description="d", category=c)
            for i, c in enumerate(categories)
        ],
        trigger_config=TriggerConfig(type=TriggerType.MANUAL),
    )


@pytest.fixture
def mock_vector_utils():
    with (
        patch(
            "app.services.todos.todo_service.store_todo_embedding", new_callable=AsyncMock
        ) as m_store,
        patch("app.services.todos.todo_service.vector_search", new_callable=AsyncMock) as m_vsearch,
        patch(
            "app.services.todos.todo_service.vector_hybrid_search", new_callable=AsyncMock
        ) as m_hybrid,
    ):
        yield {
            "vector_search": m_vsearch,
            "hybrid_search": m_hybrid,
            "store_embedding": m_store,
        }


@pytest.fixture
def mock_sync():
    with patch("app.services.todos.todo_service.schedule_user_todos_sync") as scheduled:
        yield scheduled


@pytest.fixture
def mock_workflow_queue():
    with patch("app.services.workflow.queue_service.WorkflowQueueService") as mock_cls:
        mock_cls.queue_todo_workflow_generation = AsyncMock()
        yield mock_cls


# ===========================================================================
# _get_workflow_categories_for_todos
# ===========================================================================


class TestGetWorkflowCategories:
    async def test_no_todos_with_workflow_returns_empty(self, mock_workflow_repo):
        todos = [_make_todo_doc(workflow_id=None)]
        result = await _get_workflow_categories_for_todos(todos, FAKE_USER_ID)
        assert result == {}
        mock_workflow_repo.assert_not_awaited()  # no linked workflows → no repo hit

    async def test_returns_categories_for_linked_workflows(self, mock_workflow_repo):
        todo = _make_todo_doc(todo_id=FAKE_TODO_ID, workflow_id="wf1")
        mock_workflow_repo.return_value = [_workflow_doc("wf1", ["email", "calendar"])]
        result = await _get_workflow_categories_for_todos([todo], FAKE_USER_ID)
        assert result[FAKE_TODO_ID] == ["email", "calendar"]
        mock_workflow_repo.assert_awaited_once_with(["wf1"], FAKE_USER_ID)

    async def test_categories_limited_to_three(self, mock_workflow_repo):
        todo = _make_todo_doc(todo_id=FAKE_TODO_ID, workflow_id="wf1")
        mock_workflow_repo.return_value = [
            _workflow_doc(
                "wf1",
                [
                    "ca978112ca1bbdcafac231b3",
                    "3e23e8160039594a33894f65",
                    "2e7d2c03a9507ae265ecf5b5",
                    "d",
                    "e",
                ],
            )
        ]
        result = await _get_workflow_categories_for_todos([todo], FAKE_USER_ID)
        assert result[FAKE_TODO_ID] == [
            "ca978112ca1bbdcafac231b3",
            "3e23e8160039594a33894f65",
            "2e7d2c03a9507ae265ecf5b5",
        ]

    async def test_dedupes_and_skips_empty_categories(self, mock_workflow_repo):
        todo = _make_todo_doc(todo_id=FAKE_TODO_ID, workflow_id="wf1")
        # An empty-string category is filtered; duplicates collapse to one.
        mock_workflow_repo.return_value = [_workflow_doc("wf1", ["email", "", "email"])]
        result = await _get_workflow_categories_for_todos([todo], FAKE_USER_ID)
        assert result[FAKE_TODO_ID] == ["email"]


# ===========================================================================
# TodoService CRUD
# ===========================================================================


class TestCreateTodo:
    async def test_assigns_inbox_when_no_project(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, mock_workflow_queue
    ):
        mock_todo_repo.create = AsyncMock(return_value=_make_todo_doc(project_id=FAKE_INBOX_ID))
        result = await TodoService.create_todo(TodoModel(title="Buy milk"), FAKE_USER_ID)
        mock_project_repo.get_or_create_inbox.assert_awaited_once_with(FAKE_USER_ID)
        created_doc = mock_todo_repo.create.call_args[0][0]
        assert created_doc.project_id == FAKE_INBOX_ID
        assert isinstance(result, TodoResponse)
        assert result.sub_todo_count == 0

    @pytest.mark.regression
    @pytest.mark.parametrize("owner", [NOT_A_USER_ID, UNKNOWN_USER_ID])
    async def test_an_owner_that_is_not_a_user_is_refused_before_the_write(
        self, owner, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        """Regression: create_todo saved whatever owner it was handed, "system" included."""
        with pytest.raises(auth_utils.OwnerNotFoundError):
            await TodoService.create_todo(TodoModel(title="Buy milk"), owner)

        mock_todo_repo.create.assert_not_awaited()

    async def test_validates_explicit_project(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, mock_workflow_queue
    ):
        mock_project_repo.get = AsyncMock(return_value=None)
        with pytest.raises(ValueError, match="not found"):
            await TodoService.create_todo(
                TodoModel(title="x", project_id=FAKE_PROJECT_ID), FAKE_USER_ID
            )

    async def test_create_todo_indexes_and_never_generates_a_workflow(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, mock_workflow_queue
    ):
        """create_todo is the path tracked todos take, so generation must not live in it."""
        created = _make_todo_doc(project_id=FAKE_INBOX_ID)
        mock_todo_repo.create = AsyncMock(return_value=created)
        await TodoService.create_todo(TodoModel(title="Buy milk"), FAKE_USER_ID)
        await asyncio.sleep(0)
        mock_workflow_queue.queue_todo_workflow_generation.assert_not_called()
        mock_vector_utils["store_embedding"].assert_awaited_once_with(created)

    async def test_a_classic_todo_can_be_created_already_linked(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, mock_workflow_queue
    ):
        mock_todo_repo.create = AsyncMock(return_value=_make_todo_doc(project_id=FAKE_INBOX_ID))
        await TodoService.create_todo(TodoModel(title="Buy milk", workflow_id="wf1"), FAKE_USER_ID)
        assert last_await(mock_todo_repo.create).args[0].workflow_id == "wf1"

    async def test_a_tracked_todo_cannot_be_created_with_a_workflow(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, mock_workflow_queue
    ):
        with pytest.raises(TrackedTodoWorkflowError):
            await TodoService.create_todo(
                TodoModel(title="Nightly", labels=[GAIA_TRACKED_LABEL], workflow_id="wf1"),
                FAKE_USER_ID,
            )
        mock_todo_repo.create.assert_not_awaited()

    async def test_captures_todo_created(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, mock_workflow_queue
    ):
        created = _make_todo_doc(
            project_id=FAKE_INBOX_ID,
            priority="high",
            labels=["home", "errand"],
            subtasks=[{"id": "s1", "title": "sub", "completed": False}],
        )
        mock_todo_repo.create = AsyncMock(return_value=created)
        with patch("app.services.todos.todo_service.capture") as mock_capture:
            await TodoService.create_todo(
                TodoModel(title="Buy milk", priority=Priority.HIGH), FAKE_USER_ID
            )
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER_ID),
            TodosCreated(
                priority="high",
                has_due_date=False,
                has_description=True,
                labels_count=2,
                subtasks_count=1,
                # No project on the request — the Inbox default must not read as
                # the user having chosen one.
                has_project=False,
                is_sub_todo=False,
            ),
        )

    async def test_captures_todo_created_with_chosen_project(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, mock_workflow_queue
    ):
        mock_project_repo.get = AsyncMock(
            return_value=_make_project_doc(project_id=FAKE_PROJECT_ID, name="Work")
        )
        mock_todo_repo.create = AsyncMock(return_value=_make_todo_doc(project_id=FAKE_PROJECT_ID))
        with patch("app.services.todos.todo_service.capture") as mock_capture:
            await TodoService.create_todo(
                TodoModel(title="Buy milk", project_id=FAKE_PROJECT_ID), FAKE_USER_ID
            )
        assert mock_capture.call_args.args[1].has_project is True


_THREAD = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="thread-1")
_REGISTER = "app.services.todos.external_ref_watch.register_subscription"
_UNREGISTER = "app.services.todos.external_ref_watch.unregister_subscription"
_ON_THREAD = SubscriptionCondition(
    field_name="thread_id", operator=ConditionOperator.EQUALS, value=_THREAD.id
)


async def _registered(
    *, trigger_name: str, conditions: list[SubscriptionCondition], **_: object
) -> tuple[TriggerSubscription, None, bool]:
    """Stand in for register_subscription: the stored watch, with no repairs to report."""
    return (
        TriggerSubscription(
            trigger_name=trigger_name,
            conditions=conditions,
            action=SubscriptionAction.EXECUTE,
            resolution=SubscriptionResolution.ACCOUNT,
        ),
        None,
        True,
    )


def _completed_thread_todo(
    todo_id: str = FAKE_TODO_ID, watching: tuple[str, ...] = ()
) -> TodoDocument:
    todo = _make_todo_doc(todo_id=todo_id, completed=True)
    # Its own instance, as each document read from Postgres has: equal refs, not one object.
    todo.external_ref = _THREAD.model_copy()
    todo.trigger_subscriptions = [
        TriggerSubscription(
            trigger_name=name,
            conditions=[_ON_THREAD],
            action=SubscriptionAction.EXECUTE,
            resolution=SubscriptionResolution.ACCOUNT,
        )
        for name in watching
    ]
    return todo


class TestCreateTodoWithExternalRef:
    async def test_the_ref_is_written_by_the_insert_itself(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.create = AsyncMock(return_value=_make_todo_doc())
        await TodoService.create_todo(TodoModel(title="Reply"), FAKE_USER_ID, external_ref=_THREAD)
        assert last_await(mock_todo_repo.create).args[0].external_ref == _THREAD

    async def test_a_taken_ref_raises_with_the_open_todo_that_holds_it(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        winner = _make_todo_doc(title="Reply to Sam")
        mock_todo_repo.create = AsyncMock(side_effect=AlreadyExistsError("E11000"))
        mock_todo_repo.find_open_by_external_ref = AsyncMock(return_value=winner)

        with pytest.raises(ExternalRefTakenError) as raised:
            await TodoService.create_todo(
                TodoModel(title="Reply"), FAKE_USER_ID, external_ref=_THREAD
            )

        assert raised.value.existing is winner
        mock_todo_repo.find_open_by_external_ref.assert_awaited_once_with(FAKE_USER_ID, _THREAD)
        mock_vector_utils["store_embedding"].assert_not_awaited()

    async def test_a_duplicate_key_with_no_open_holder_is_not_disguised(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.create = AsyncMock(side_effect=AlreadyExistsError("E11000"))
        mock_todo_repo.find_open_by_external_ref = AsyncMock(return_value=None)
        with pytest.raises(AlreadyExistsError):
            await TodoService.create_todo(
                TodoModel(title="Reply"), FAKE_USER_ID, external_ref=_THREAD
            )

    async def test_a_duplicate_key_without_a_ref_propagates(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.create = AsyncMock(side_effect=AlreadyExistsError("E11000"))
        mock_todo_repo.find_open_by_external_ref = AsyncMock()
        with pytest.raises(AlreadyExistsError):
            await TodoService.create_todo(TodoModel(title="Reply"), FAKE_USER_ID)
        mock_todo_repo.find_open_by_external_ref.assert_not_awaited()


class TestCreateSubTodo:
    async def test_the_parent_is_written_by_the_insert_itself(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.create = AsyncMock(return_value=_make_todo_doc(parent_todo_id=_PARENT))

        await TodoService.create_todo(
            TodoModel(title="Reply"), FAKE_USER_ID, parent_todo_id=_PARENT
        )

        assert last_await(mock_todo_repo.create).args[0].parent_todo_id == _PARENT

    def test_a_client_cannot_name_a_parent_on_the_create_request(self):
        """Only the tracked-todo service sets a parent, after validating it."""
        assert "parent_todo_id" not in TodoModel.model_fields

    async def test_the_created_event_says_whether_it_is_a_sub_todo(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.create = AsyncMock(return_value=_make_todo_doc(parent_todo_id=_PARENT))
        with patch("app.services.todos.todo_service.capture") as capture:
            await TodoService.create_todo(
                TodoModel(title="Reply"), FAKE_USER_ID, parent_todo_id=_PARENT
            )

        assert capture.call_args.args[1].is_sub_todo is True


class TestSubTodoCounts:
    """A parent row carries its open sub-todo count; the UI shows it as a chip."""

    async def test_each_listed_todo_carries_its_own_count(
        self, mock_todo_repo, mock_project_repo, mock_workflow_repo
    ):
        desk = _make_todo_doc(todo_id=_PARENT, vfs_path="/workspace/gaia-tasks/x")
        plain = _make_todo_doc()
        mock_todo_repo.list_page = AsyncMock(return_value=TodoPage(items=[desk, plain], total=2))
        mock_todo_repo.count_open_sub_todos = AsyncMock(return_value={_PARENT: 3})

        result = await TodoService.list_todos(
            FAKE_USER_ID, TodoSearchParams(mode=SearchMode.TEXT, page=1, per_page=50)
        )

        by_id = {item.id: item for item in result.data}
        assert by_id[_PARENT].sub_todo_count == 3
        assert by_id[plain.id].sub_todo_count == 0
        mock_todo_repo.count_open_sub_todos.assert_awaited_once_with(
            FAKE_USER_ID, [_PARENT, plain.id]
        )

    async def test_a_single_todo_carries_its_count_and_its_parent(
        self, mock_todo_repo, mock_project_repo
    ):
        mock_todo_repo.get = AsyncMock(
            return_value=_make_todo_doc(todo_id=FAKE_TODO_ID, parent_todo_id=_PARENT)
        )
        mock_todo_repo.count_open_sub_todos = AsyncMock(return_value={FAKE_TODO_ID: 2})

        result = await TodoService.get_todo(FAKE_TODO_ID, FAKE_USER_ID)

        assert result.sub_todo_count == 2
        assert result.parent_todo_id == _PARENT
        mock_todo_repo.count_open_sub_todos.assert_awaited_once_with(FAKE_USER_ID, [FAKE_TODO_ID])

    async def test_listing_one_parents_sub_todos_is_not_scoped_to_the_inbox(
        self, mock_todo_repo, mock_project_repo, mock_workflow_repo
    ):
        mock_todo_repo.list_page = AsyncMock(return_value=TodoPage(items=[], total=0))

        await TodoService.list_todos(
            FAKE_USER_ID,
            TodoSearchParams(mode=SearchMode.TEXT, page=1, per_page=50, parent_todo_id=_PARENT),
        )

        assert last_await(mock_todo_repo.list_page).kwargs["inbox_project_id"] is None
        assert last_await(mock_todo_repo.list_page).kwargs["params"].parent_todo_id == _PARENT


class TestGetTodo:
    async def test_not_found_raises(self, mock_todo_repo, mock_project_repo):
        mock_todo_repo.get = AsyncMock(return_value=None)
        with pytest.raises(TodoNotFoundError) as raised:
            await TodoService.get_todo(FAKE_TODO_ID, FAKE_USER_ID)
        assert raised.value.todo_id == FAKE_TODO_ID

    async def test_returns_response(self, mock_todo_repo, mock_project_repo):
        mock_todo_repo.get = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))
        result = await TodoService.get_todo(FAKE_TODO_ID, FAKE_USER_ID)
        assert isinstance(result, TodoResponse)
        assert result.id == FAKE_TODO_ID
        assert result.sub_todo_count == 0

    async def test_enriches_workflow_categories(
        self, mock_todo_repo, mock_project_repo, mock_workflow_repo
    ):
        mock_todo_repo.get = AsyncMock(
            return_value=_make_todo_doc(todo_id=FAKE_TODO_ID, workflow_id="wf1")
        )
        mock_workflow_repo.return_value = [_workflow_doc("wf1", ["email"])]
        result = await TodoService.get_todo(FAKE_TODO_ID, FAKE_USER_ID)
        assert result.workflow_categories == ["email"]
        mock_workflow_repo.assert_awaited_once_with(["wf1"], FAKE_USER_ID)

    async def test_a_workflow_linked_todo_still_carries_its_pending_approval(
        self, mock_todo_repo, mock_project_repo, mock_workflow_repo
    ):
        mock_todo_repo.get = AsyncMock(
            return_value=_make_todo_doc(todo_id=FAKE_TODO_ID, workflow_id="wf1")
        )
        mock_workflow_repo.return_value = [_workflow_doc("wf1", ["email"])]
        live_row = SimpleNamespace(
            owner_id=FAKE_TODO_ID, approval_id="ap_1", conversation_id="conv-9"
        )
        with patch(
            "app.services.todos.todo_service.pending_approvals_by_owner",
            new=AsyncMock(return_value={FAKE_TODO_ID: live_row}),
        ):
            result = await TodoService.get_todo(FAKE_TODO_ID, FAKE_USER_ID)
        assert result.pending_approval == PendingApprovalRef(
            approval_id="ap_1", conversation_id="conv-9"
        )


class TestListTodos:
    async def test_delegates_to_list_page(
        self, mock_todo_repo, mock_project_repo, mock_workflow_repo
    ):
        mock_todo_repo.list_page = AsyncMock(
            return_value=TodoPage(items=[_make_todo_doc(), _make_todo_doc()], total=2)
        )
        params = TodoSearchParams(mode=SearchMode.TEXT, page=1, per_page=50)
        result = await TodoService.list_todos(FAKE_USER_ID, params)
        assert result.meta.total == 2
        assert len(result.data) == 2

    async def test_each_listed_todo_carries_its_own_workflow_categories(
        self, mock_todo_repo, mock_project_repo, mock_workflow_repo
    ):
        linked = _make_todo_doc(workflow_id="wf1")
        plain = _make_todo_doc()
        mock_todo_repo.list_page = AsyncMock(return_value=TodoPage(items=[linked, plain], total=2))
        mock_workflow_repo.return_value = [_workflow_doc("wf1", ["email"])]
        params = TodoSearchParams(mode=SearchMode.TEXT, page=1, per_page=50)
        result = await TodoService.list_todos(FAKE_USER_ID, params)
        by_id = {item.id: item for item in result.data}
        assert by_id[linked.id].workflow_categories == ["email"]
        assert by_id[plain.id].workflow_categories == []

    async def test_workflow_enrichment_is_scoped_to_the_requesting_user(
        self, mock_todo_repo, mock_project_repo, mock_workflow_repo
    ):
        linked = _make_todo_doc(workflow_id="wf1")
        mock_todo_repo.list_page = AsyncMock(return_value=TodoPage(items=[linked], total=1))
        mock_workflow_repo.return_value = [_workflow_doc("wf1", ["email"])]
        params = TodoSearchParams(mode=SearchMode.TEXT, page=1, per_page=50)
        await TodoService.list_todos(FAKE_USER_ID, params)
        mock_workflow_repo.assert_awaited_once_with(["wf1"], FAKE_USER_ID)

    async def test_the_unfiltered_list_scopes_to_the_users_inbox(
        self, mock_todo_repo, mock_project_repo, mock_workflow_repo
    ):
        mock_todo_repo.list_page = AsyncMock(return_value=TodoPage(items=[], total=0))

        await TodoService.list_todos(FAKE_USER_ID, TodoSearchParams(mode=SearchMode.TEXT))

        mock_project_repo.get_or_create_inbox.assert_awaited_once_with(FAKE_USER_ID)
        assert last_await(mock_todo_repo.list_page).kwargs["inbox_project_id"] == FAKE_INBOX_ID

    async def test_an_overdue_list_is_not_scoped_to_the_inbox(
        self, mock_todo_repo, mock_project_repo, mock_workflow_repo
    ):
        mock_todo_repo.list_page = AsyncMock(return_value=TodoPage(items=[], total=0))
        params = TodoSearchParams(mode=SearchMode.TEXT, overdue=True, day_window=_WINDOW)

        await TodoService.list_todos(FAKE_USER_ID, params)

        mock_project_repo.get_or_create_inbox.assert_not_awaited()
        assert last_await(mock_todo_repo.list_page).kwargs["inbox_project_id"] is None

    async def test_stats_are_computed_on_the_users_day(
        self, mock_todo_repo, mock_project_repo, mock_workflow_repo
    ):
        mock_todo_repo.list_page = AsyncMock(return_value=TodoPage(items=[], total=0))
        mock_todo_repo.compute_stats = AsyncMock(return_value=TodoStats(total=7))
        params = TodoSearchParams(mode=SearchMode.TEXT, include_stats=True, day_window=_WINDOW)

        result = await TodoService.list_todos(FAKE_USER_ID, params)

        assert result.stats == TodoStats(total=7)
        mock_todo_repo.compute_stats.assert_awaited_once_with(user_id=FAKE_USER_ID, window=_WINDOW)

    async def test_search_stats_are_computed_on_the_users_day(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils
    ):
        mock_vector_utils["vector_search"].return_value = []
        mock_todo_repo.compute_stats = AsyncMock(return_value=TodoStats(total=4))
        params = TodoSearchParams(
            q="find", mode=SearchMode.SEMANTIC, include_stats=True, day_window=_WINDOW
        )

        result = await TodoService.list_todos(FAKE_USER_ID, params)

        assert result.stats == TodoStats(total=4)
        mock_todo_repo.compute_stats.assert_awaited_once_with(user_id=FAKE_USER_ID, window=_WINDOW)

    async def test_stats_without_a_day_window_fail_loud(
        self, mock_todo_repo, mock_project_repo, mock_workflow_repo
    ):
        mock_todo_repo.list_page = AsyncMock(return_value=TodoPage(items=[], total=0))

        with pytest.raises(ValueError, match="day_window"):
            await TodoService.list_todos(
                FAKE_USER_ID, TodoSearchParams(mode=SearchMode.TEXT, include_stats=True)
            )

    async def test_semantic_route_uses_vector_search(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils
    ):
        mock_vector_utils["vector_search"].return_value = []
        params = TodoSearchParams(
            q="find",
            mode=SearchMode.SEMANTIC,
            page=1,
            per_page=50,
            completed=True,
            priority=Priority.HIGH,
            project_id=FAKE_PROJECT_ID,
        )
        await TodoService.list_todos(FAKE_USER_ID, params)
        mock_vector_utils["vector_search"].assert_awaited_once()
        assert mock_vector_utils["vector_search"].await_args.kwargs["user_id"] == FAKE_USER_ID
        mock_todo_repo.list_page.assert_not_called()
        # The request's narrowing reaches the vector search, priority as its stored string.
        assert mock_vector_utils["vector_search"].await_args.kwargs["filters"] == TodoSearchFilters(
            completed=True, priority="high", project_id=FAKE_PROJECT_ID
        )

    @pytest.mark.parametrize("mode", [SearchMode.SEMANTIC, SearchMode.HYBRID])
    async def test_a_search_within_one_parent_matches_its_sub_todos_by_text(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_workflow_repo, mode
    ):
        """The vector top-k cut must not come first: a parent's later-ranked children would be lost."""
        mock_todo_repo.list_page = AsyncMock(return_value=TodoPage(items=[], total=0))
        params = TodoSearchParams(q="reply", mode=mode, page=1, per_page=50, parent_todo_id=_PARENT)

        await TodoService.list_todos(FAKE_USER_ID, params)

        mock_vector_utils["vector_search"].assert_not_awaited()
        mock_vector_utils["hybrid_search"].assert_not_awaited()
        searched = last_await(mock_todo_repo.list_page).kwargs["params"]
        assert (searched.q, searched.mode, searched.parent_todo_id) == (
            "reply",
            SearchMode.TEXT,
            _PARENT,
        )


class TestUpdateTodo:
    @pytest.mark.parametrize(
        ("updates", "reembedded"),
        [
            (TodoUpdateRequest(title="new"), True),
            (TodoUpdateRequest(completed=True), True),
            (TodoUpdateRequest(due_date=datetime(2026, 12, 6, tzinfo=UTC)), False),
            (TodoUpdateRequest(scheduled_at=datetime(2026, 12, 6, tzinfo=UTC)), False),
        ],
    )
    async def test_only_an_update_of_the_embedded_text_embeds_the_todo_again(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, updates, reembedded
    ):
        mock_todo_repo.update = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))

        await TodoService.update_todo(FAKE_TODO_ID, updates, FAKE_USER_ID)

        assert mock_vector_utils["store_embedding"].await_count == int(reembedded)

    async def test_not_found_raises(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.update = AsyncMock(return_value=None)
        with pytest.raises(TodoNotFoundError) as raised:
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(title="new"), FAKE_USER_ID
            )
        assert raised.value.todo_id == FAKE_TODO_ID

    async def test_a_workflow_link_goes_through_link_workflow(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, mock_workflow_repo
    ):
        linked = _make_todo_doc(todo_id=FAKE_TODO_ID, workflow_id="wf1")
        mock_todo_repo.link_workflow = AsyncMock(return_value=linked)
        mock_todo_repo.get = AsyncMock(return_value=linked)
        result = await TodoService.update_todo(
            FAKE_TODO_ID, TodoUpdateRequest(workflow_id="wf1"), FAKE_USER_ID
        )
        mock_todo_repo.link_workflow.assert_awaited_once_with(
            FAKE_TODO_ID, user_id=FAKE_USER_ID, workflow_id="wf1"
        )
        mock_todo_repo.update.assert_not_awaited()
        assert result.workflow_id == "wf1"
        assert mock_todo_repo.get.await_args == call(FAKE_TODO_ID, user_id=FAKE_USER_ID)

    async def test_an_edited_parent_still_reports_its_open_sub_todos(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        edited = _make_todo_doc(todo_id=FAKE_TODO_ID, title="Inbox desk")
        mock_todo_repo.get = AsyncMock(return_value=edited)
        mock_todo_repo.update = AsyncMock(return_value=edited)
        mock_todo_repo.count_open_sub_todos = AsyncMock(return_value={FAKE_TODO_ID: 2})

        result = await TodoService.update_todo(
            FAKE_TODO_ID, TodoUpdateRequest(title="Inbox desk"), FAKE_USER_ID
        )

        assert result.sub_todo_count == 2
        mock_todo_repo.count_open_sub_todos.assert_awaited_once_with(FAKE_USER_ID, [FAKE_TODO_ID])

    @pytest.mark.parametrize(
        ("delivery", "released"), [(WorkflowDelivery.NOW, True), (WorkflowDelivery.SILENT, False)]
    )
    async def test_switching_a_held_delivery_to_now_releases_what_the_todo_held(
        self,
        mock_todo_repo,
        mock_project_repo,
        mock_vector_utils,
        mock_sync,
        monkeypatch: pytest.MonkeyPatch,
        delivery: WorkflowDelivery,
        released: bool,
    ):
        """Regression: a todo moved to Tell me now left its held results waiting for the brief."""
        mock_todo_repo.update = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))
        release = AsyncMock()
        monkeypatch.setattr("app.services.briefing.held.release_held_items", release)

        await TodoService.update_todo(
            FAKE_TODO_ID, TodoUpdateRequest(delivery=delivery), FAKE_USER_ID
        )

        assert release.await_args_list == (
            [call(FAKE_USER_ID, source_ids=[FAKE_TODO_ID])] if released else []
        )

    async def test_a_new_title_retitles_the_todos_chat(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, retitled_chats
    ):
        """Regression: the chat kept the todo's first title, so its tab still named the old one."""
        edited = _make_todo_doc(todo_id=FAKE_TODO_ID, title="Watch production")
        mock_todo_repo.update = AsyncMock(return_value=edited)

        await TodoService.update_todo(
            FAKE_TODO_ID, TodoUpdateRequest(title="Watch production"), FAKE_USER_ID
        )

        retitled_chats.assert_awaited_once_with(FAKE_USER_ID, [FAKE_TODO_ID], "Watch production")

    async def test_a_chat_that_cannot_be_retitled_fails_the_rename_before_it_is_saved(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, retitled_chats
    ):
        """Regression: the todo was saved first, so a failed retitle answered 500 for a saved rename and skipped its sync."""
        mock_todo_repo.update = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))
        retitled_chats.side_effect = RuntimeError("db is down")

        with pytest.raises(RuntimeError, match="db is down"):
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(title="Watch production"), FAKE_USER_ID
            )

        mock_todo_repo.update.assert_not_awaited()

    async def test_an_edit_that_keeps_the_title_leaves_the_chat_alone(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, retitled_chats
    ):
        mock_todo_repo.update = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))

        await TodoService.update_todo(
            FAKE_TODO_ID, TodoUpdateRequest(priority=Priority.HIGH), FAKE_USER_ID
        )

        retitled_chats.assert_not_awaited()

    async def test_a_tracked_todo_refuses_a_workflow_link(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        tracked = _make_todo_doc(todo_id=FAKE_TODO_ID)
        tracked.labels = [GAIA_TRACKED_LABEL]
        mock_todo_repo.get = AsyncMock(return_value=tracked)
        with pytest.raises(TrackedTodoWorkflowError) as refused:
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(workflow_id="wf1"), FAKE_USER_ID
            )
        mock_todo_repo.get.assert_awaited_once_with(FAKE_TODO_ID, user_id=FAKE_USER_ID)
        assert refused.value.message == (
            "Tracked todos run on the agent from their canvas and never link a workflow"
        )

    @pytest.mark.parametrize(
        ("existing_labels", "workflow_id", "new_labels"),
        [
            ([], None, [GAIA_TRACKED_LABEL]),  # tracks a classic todo
            ([], "wf1", [GAIA_TRACKED_LABEL]),  # tracks a linked todo
            ([GAIA_TRACKED_LABEL], None, ["errands"]),  # untracks a todo that keeps its canvas
        ],
    )
    async def test_a_label_edit_cannot_change_whether_a_todo_is_tracked(
        self,
        mock_todo_repo,
        mock_project_repo,
        mock_vector_utils,
        mock_sync,
        existing_labels,
        workflow_id,
        new_labels,
    ):
        existing = _make_todo_doc(
            todo_id=FAKE_TODO_ID, labels=existing_labels, workflow_id=workflow_id
        )
        mock_todo_repo.get = AsyncMock(return_value=existing)
        with pytest.raises(TrackedLabelChangeError) as refused:
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(labels=new_labels), FAKE_USER_ID
            )
        assert refused.value.status_code == 400
        assert refused.value.message == "A label change cannot add or remove the tracked label"
        mock_todo_repo.get.assert_awaited_once_with(FAKE_TODO_ID, user_id=FAKE_USER_ID)
        mock_todo_repo.update.assert_not_awaited()

    async def test_linking_and_tracking_in_one_update_is_refused_before_any_write(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        """Regression for #1269 review: the link landed first, then the tracked label."""
        mock_todo_repo.get = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))
        with pytest.raises(TrackedLabelChangeError):
            await TodoService.update_todo(
                FAKE_TODO_ID,
                TodoUpdateRequest(workflow_id="wf1", labels=[GAIA_TRACKED_LABEL]),
                FAKE_USER_ID,
            )
        mock_todo_repo.link_workflow.assert_not_awaited()
        mock_todo_repo.update.assert_not_awaited()

    async def test_a_tracked_todo_with_a_legacy_link_can_still_be_relabelled(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, mock_workflow_repo
    ):
        """Tracked todos created before this change may still hold a workflow_id nothing reads."""
        legacy = _make_todo_doc(
            todo_id=FAKE_TODO_ID, labels=[GAIA_TRACKED_LABEL], workflow_id="wf-legacy"
        )
        mock_todo_repo.get = AsyncMock(return_value=legacy)
        mock_todo_repo.update = AsyncMock(return_value=legacy)
        labels = [GAIA_TRACKED_LABEL, "errands"]
        await TodoService.update_todo(FAKE_TODO_ID, TodoUpdateRequest(labels=labels), FAKE_USER_ID)
        assert last_await(mock_todo_repo.update).kwargs["update"].labels == labels

    async def test_relabelling_a_linked_classic_todo_is_allowed(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, mock_workflow_repo
    ):
        linked = _make_todo_doc(todo_id=FAKE_TODO_ID, workflow_id="wf1")
        mock_todo_repo.get = AsyncMock(return_value=linked)
        mock_todo_repo.update = AsyncMock(return_value=linked)
        await TodoService.update_todo(
            FAKE_TODO_ID, TodoUpdateRequest(labels=["errands"]), FAKE_USER_ID
        )
        assert last_await(mock_todo_repo.update).kwargs["update"].labels == ["errands"]

    async def test_a_link_refused_after_the_check_is_a_conflict(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        """The check passed, so a refused link means the todo became tracked mid-update."""
        mock_todo_repo.get = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))
        mock_todo_repo.link_workflow = AsyncMock(return_value=None)
        with pytest.raises(TrackedTodoWorkflowError):
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(workflow_id="wf1"), FAKE_USER_ID
            )
        mock_todo_repo.get.assert_awaited_once_with(FAKE_TODO_ID, user_id=FAKE_USER_ID)
        mock_todo_repo.update.assert_not_awaited()

    async def test_a_workflow_link_to_a_missing_todo_is_not_found(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        with pytest.raises(TodoNotFoundError) as raised:
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(workflow_id="wf1"), FAKE_USER_ID
            )
        assert raised.value.todo_id == FAKE_TODO_ID

    async def test_a_plain_todos_display_recurrence_is_stored_exactly_as_sent(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        """Mobile sends an RRULE for a plain todo; nothing runs it, so it is stored verbatim."""
        rrule = "FREQ=WEEKLY;INTERVAL=1;BYDAY=MO,WE"
        plain = _make_todo_doc(todo_id=FAKE_TODO_ID)
        mock_todo_repo.get = AsyncMock(return_value=plain)
        mock_todo_repo.update = AsyncMock(return_value=plain)

        await TodoService.update_todo(
            FAKE_TODO_ID, TodoUpdateRequest(recurrence=rrule), FAKE_USER_ID
        )

        assert last_await(mock_todo_repo.update).kwargs["update"].recurrence == rrule

    @pytest.mark.parametrize(
        ("recurrence", "message"),
        [
            ("* * * * *", "Schedules can repeat at most once an hour."),
            ("FREQ=DAILY", "Use 5 fields: minute hour day month weekday."),
        ],
    )
    async def test_a_tracked_todos_recurrence_is_a_run_schedule_and_is_held_to_the_rule(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, recurrence, message
    ):
        tracked = _make_todo_doc(
            todo_id=FAKE_TODO_ID, labels=[GAIA_TRACKED_LABEL], vfs_path="/workspace/t"
        )
        mock_todo_repo.get = AsyncMock(return_value=tracked)

        with pytest.raises(AppError) as refused:
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(recurrence=recurrence), FAKE_USER_ID
            )

        assert refused.value.status_code == 422
        assert refused.value.message == message
        mock_todo_repo.update.assert_not_awaited()

    async def test_a_tracked_todo_accepts_an_hourly_or_shortcut_schedule(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        tracked = _make_todo_doc(todo_id=FAKE_TODO_ID, labels=[GAIA_TRACKED_LABEL])
        mock_todo_repo.get = AsyncMock(return_value=tracked)
        mock_todo_repo.update = AsyncMock(return_value=tracked)

        await TodoService.update_todo(
            FAKE_TODO_ID, TodoUpdateRequest(recurrence="every_1h"), FAKE_USER_ID
        )

        assert last_await(mock_todo_repo.update).kwargs["update"].recurrence == "every_1h"

    async def test_updates_and_returns(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        updated = _make_todo_doc(todo_id=FAKE_TODO_ID, title="new")
        mock_todo_repo.update = AsyncMock(return_value=updated)
        result = await TodoService.update_todo(
            FAKE_TODO_ID, TodoUpdateRequest(title="new"), FAKE_USER_ID
        )
        assert result.title == "new"
        update = mock_todo_repo.update.call_args.kwargs["update"]
        assert update.title == "new"
        mock_vector_utils["store_embedding"].assert_awaited_once_with(updated)

    async def test_captures_todo_updated(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.update = AsyncMock(
            return_value=_make_todo_doc(
                todo_id=FAKE_TODO_ID,
                title="new",
                priority="high",
                subtasks=[{"id": "s1", "title": "sub", "completed": False}],
            )
        )
        with patch("app.services.todos.todo_service.capture") as mock_capture:
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(title="new"), FAKE_USER_ID
            )
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER_ID),
            TodosUpdated(
                changed_field_count=1,
                changed_fields=["title"],
                todo_id=FAKE_TODO_ID,
                priority="high",
                has_due_date=False,
                has_subtasks=True,
            ),
        )

    async def test_captures_completed_toggle(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.update = AsyncMock(
            return_value=_make_todo_doc(todo_id=FAKE_TODO_ID, completed=True, priority="medium")
        )
        with patch("app.services.todos.todo_service.capture") as mock_capture:
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(completed=True), FAKE_USER_ID
            )
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER_ID),
            TodosToggled(
                completed=True,
                todo_id=FAKE_TODO_ID,
                priority="medium",
                has_due_date=False,
            ),
        )

    @time_machine.travel(_COMPLETED_AT, tick=False)
    async def test_a_todo_the_user_completes_is_stamped_as_theirs(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.update = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))

        await TodoService.update_todo(FAKE_TODO_ID, TodoUpdateRequest(completed=True), FAKE_USER_ID)

        written = last_await(mock_todo_repo.update).kwargs["update"]
        assert written.completed_by is TodoCompleter.USER
        assert written.completed_at == _COMPLETED_AT

    async def test_completing_tracked_routes_through_service(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        tracked = _make_todo_doc(todo_id=FAKE_TODO_ID, vfs_path="/users/u/todos/t")

        async def owners_todo(todo_id: str, *, user_id: str) -> TodoDocument | None:
            return tracked if (todo_id, user_id) == (FAKE_TODO_ID, FAKE_USER_ID) else None

        mock_todo_repo.get = AsyncMock(side_effect=owners_todo)
        mock_todo_repo.update = AsyncMock(return_value=tracked)
        with patch(_COMPLETE_TRACKED, new_callable=AsyncMock, return_value=True) as complete:
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(completed=True), FAKE_USER_ID
            )
            complete.assert_awaited_once_with(
                FAKE_TODO_ID, FAKE_USER_ID, summary=None, by=TodoCompleter.USER
            )
        # That service sets the completion itself, so nothing is left for this update to write.
        mock_todo_repo.update.assert_not_awaited()

    async def test_a_failed_tracked_completion_is_a_warning_naming_the_todo(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        tracked = _make_todo_doc(todo_id=FAKE_TODO_ID, vfs_path="/users/u/todos/t")
        mock_todo_repo.get = AsyncMock(return_value=tracked)
        mock_todo_repo.update = AsyncMock(return_value=tracked)
        with (
            patch(_COMPLETE_TRACKED, new_callable=AsyncMock, side_effect=RuntimeError("vfs down")),
            patch("app.services.todos.todo_service.log") as log,
        ):
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(completed=True), FAKE_USER_ID
            )
        log.warning.assert_called_once_with(
            "tracked_todo.ui_complete_failed", todo_id=FAKE_TODO_ID, error="vfs down"
        )


class TestSubtaskWrites:
    """Each subtask change is its own row's write, then what any todo edit owes."""

    @pytest.fixture
    def written(self, mock_todo_repo, mock_vector_utils) -> TodoDocument:
        todo = _make_todo_doc(
            todo_id=FAKE_TODO_ID, subtasks=[{"id": "s1", "title": "Buy milk", "completed": True}]
        )
        for method in ("get", "add_subtask", "set_subtask_fields", "remove_subtask"):
            setattr(mock_todo_repo, method, AsyncMock(return_value=todo))
        return todo

    async def test_an_add_writes_one_open_subtask_with_an_id_of_its_own(
        self, mock_todo_repo, mock_sync, written
    ):
        result = await add_subtask(FAKE_TODO_ID, "Buy milk", FAKE_USER_ID)

        added = last_await(mock_todo_repo.add_subtask)
        assert added.args == (FAKE_TODO_ID,)
        assert added.kwargs["user_id"] == FAKE_USER_ID
        subtask = added.kwargs["subtask"]
        assert (subtask.title, subtask.completed) == ("Buy milk", False)
        assert uuid.UUID(subtask.id)
        assert result.id == FAKE_TODO_ID

        await add_subtask(FAKE_TODO_ID, "Buy milk", FAKE_USER_ID)
        again = last_await(mock_todo_repo.add_subtask).kwargs["subtask"]
        assert again.id != subtask.id

    async def test_an_edit_and_a_removal_name_the_one_subtask(
        self, mock_todo_repo, mock_sync, written
    ):
        edited = await edit_subtask(FAKE_TODO_ID, "s1", FAKE_USER_ID, title=None, completed=True)
        removed = await remove_subtask(FAKE_TODO_ID, "s1", FAKE_USER_ID)

        mock_todo_repo.set_subtask_fields.assert_awaited_once_with(
            FAKE_TODO_ID, user_id=FAKE_USER_ID, subtask_id="s1", title=None, completed=True
        )
        mock_todo_repo.remove_subtask.assert_awaited_once_with(
            FAKE_TODO_ID, user_id=FAKE_USER_ID, subtask_id="s1"
        )
        assert (edited.id, removed.id) == (FAKE_TODO_ID, FAKE_TODO_ID)

    async def test_a_reworded_subtask_is_written_with_its_new_words(
        self, mock_todo_repo, mock_sync, mock_vector_utils, written
    ):
        with patch("app.services.todos.todo_service.spawn_logged_task") as spawned:
            await edit_subtask(FAKE_TODO_ID, "s1", FAKE_USER_ID, title="Oat milk", completed=None)

        assert last_await(mock_todo_repo.set_subtask_fields).kwargs["title"] == "Oat milk"
        name, refresh = spawned.call_args.args
        assert name == "todo_search_refresh"
        refresh.close()

    async def test_removing_one_the_todo_does_not_have_says_so_and_changes_nothing(
        self, mock_todo_repo, mock_sync, written
    ):
        mock_todo_repo.remove_subtask.return_value = None
        with (
            patch("app.services.todos.todo_service.capture") as captured,
            pytest.raises(SubtaskNotFoundError, match="Checklist item gone not found"),
        ):
            await remove_subtask(FAKE_TODO_ID, "gone", FAKE_USER_ID)

        mock_todo_repo.get.assert_awaited_once_with(FAKE_TODO_ID, user_id=FAKE_USER_ID)
        captured.assert_not_called()
        mock_sync.assert_not_called()

    async def test_a_change_reaches_the_todo_files_and_analytics(
        self, mock_sync, mock_vector_utils, written
    ):
        with patch("app.services.todos.todo_service.capture") as captured:
            await remove_subtask(FAKE_TODO_ID, "s1", FAKE_USER_ID)

        mock_sync.assert_called_once_with(FAKE_USER_ID)
        captured.assert_called_once_with(UserId(FAKE_USER_ID), TodosUpdated(is_subtask=True))

    @pytest.mark.parametrize(
        ("write", "is_reworded"),
        [
            (lambda: add_subtask(FAKE_TODO_ID, "Buy milk", FAKE_USER_ID), True),
            (lambda: remove_subtask(FAKE_TODO_ID, "s1", FAKE_USER_ID), True),
            (
                lambda: edit_subtask(
                    FAKE_TODO_ID, "s1", FAKE_USER_ID, title="Oat milk", completed=None
                ),
                True,
            ),
            (
                lambda: edit_subtask(FAKE_TODO_ID, "s1", FAKE_USER_ID, title=None, completed=True),
                False,
            ),
        ],
        ids=["add", "remove", "reword", "tick"],
    )
    async def test_search_is_refreshed_behind_the_answer_and_only_for_new_words(
        self, mock_sync, mock_vector_utils, written, write, is_reworded
    ):
        started, embedded = asyncio.Event(), asyncio.Event()

        async def slow_embedder(todo: TodoDocument) -> bool:
            assert todo is written
            started.set()
            await embedded.wait()
            return True

        mock_vector_utils["store_embedding"].side_effect = slow_embedder

        result = await asyncio.wait_for(write(), timeout=1)
        await asyncio.sleep(0)

        assert result.id == FAKE_TODO_ID
        assert started.is_set() is is_reworded
        embedded.set()

    @staticmethod
    def _holding(*titles: str) -> TodoDocument:
        return _make_todo_doc(
            todo_id=FAKE_TODO_ID,
            subtasks=[{"id": title, "title": title, "completed": False} for title in titles],
        )

    async def test_a_refresh_that_a_later_add_passed_stores_the_newer_words_too(
        self, mock_todo_repo, mock_sync, mock_vector_utils, written
    ):
        """Three adds, three refreshes: the slowest finished last, and search lost the newest item."""
        first, all_three = self._holding("Milk"), self._holding("Milk", "Eggs", "Bread")
        mock_todo_repo.add_subtask = AsyncMock(return_value=first)
        mock_todo_repo.get = AsyncMock(side_effect=[all_three, all_three])
        stored = mock_vector_utils["store_embedding"]
        stored.return_value = True

        await add_subtask(FAKE_TODO_ID, "Milk", FAKE_USER_ID)
        await quiet()

        assert [call.args[0] for call in stored.await_args_list] == [first, all_three]
        mock_todo_repo.get.assert_awaited_with(FAKE_TODO_ID, user_id=FAKE_USER_ID)

    @pytest.mark.parametrize(
        ("is_stored", "later", "reads"),
        [(False, "Eggs", 0), (True, None, 1)],
        ids=["the store failed", "the todo is gone"],
    )
    async def test_a_refresh_stops_where_there_is_nothing_more_to_store(
        self, mock_todo_repo, mock_sync, mock_vector_utils, written, is_stored, later, reads
    ):
        mock_todo_repo.get = AsyncMock(return_value=self._holding(later) if later else None)
        mock_vector_utils["store_embedding"].return_value = is_stored

        await add_subtask(FAKE_TODO_ID, "Buy milk", FAKE_USER_ID)
        await quiet()

        mock_vector_utils["store_embedding"].assert_awaited_once_with(written)
        assert mock_todo_repo.get.await_count == reads

    async def test_an_edit_of_a_subtask_the_todo_lacks_changes_nothing_else(
        self, mock_todo_repo, mock_sync, mock_vector_utils, written
    ):
        with pytest.raises(SubtaskNotFoundError, match="Checklist item s9 not found"):
            await edit_subtask(FAKE_TODO_ID, "s9", FAKE_USER_ID, title="New", completed=None)

        mock_sync.assert_not_called()
        mock_vector_utils["store_embedding"].assert_not_awaited()

    @pytest.mark.parametrize(
        "write",
        [
            lambda: add_subtask(FAKE_TODO_ID, "Buy milk", FAKE_USER_ID),
            lambda: edit_subtask(FAKE_TODO_ID, "s1", FAKE_USER_ID, title="Oat", completed=None),
            lambda: remove_subtask(FAKE_TODO_ID, "s1", FAKE_USER_ID),
        ],
        ids=["add", "edit", "remove"],
    )
    async def test_a_missing_todo_is_named(self, mock_todo_repo, mock_sync, write):
        for method in ("get", "add_subtask", "set_subtask_fields", "remove_subtask"):
            setattr(mock_todo_repo, method, AsyncMock(return_value=None))

        with pytest.raises(TodoNotFoundError) as raised:
            await write()

        assert raised.value.todo_id == FAKE_TODO_ID
        mock_sync.assert_not_called()


class TestDeleteTodo:
    async def test_not_found_raises(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.get = AsyncMock(return_value=None)
        with pytest.raises(TodoNotFoundError) as raised:
            await TodoService.delete_todo(FAKE_TODO_ID, FAKE_USER_ID)
        assert raised.value.todo_id == FAKE_TODO_ID

    async def test_a_todo_gone_between_read_and_delete_is_not_found(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.get = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))
        mock_todo_repo.delete = AsyncMock(return_value=False)
        with pytest.raises(TodoNotFoundError) as raised:
            await TodoService.delete_todo(FAKE_TODO_ID, FAKE_USER_ID)
        assert raised.value.todo_id == FAKE_TODO_ID

    async def test_deletes(self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync):
        mock_todo_repo.get = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))
        mock_todo_repo.delete = AsyncMock(return_value=True)
        await TodoService.delete_todo(FAKE_TODO_ID, FAKE_USER_ID)
        mock_todo_repo.delete.assert_awaited_once_with(FAKE_TODO_ID, user_id=FAKE_USER_ID)

    async def test_captures_todo_deleted(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.get = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))
        mock_todo_repo.delete = AsyncMock(return_value=True)
        with patch("app.services.todos.todo_service.capture") as mock_capture:
            await TodoService.delete_todo(FAKE_TODO_ID, FAKE_USER_ID)
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER_ID), TodosDeleted(todo_id=FAKE_TODO_ID)
        )

    async def test_a_subscribed_todo_unregisters_before_the_document_goes(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        """Once the document is deleted nothing names its Composio trigger, so teardown must run before delete or it leaks forever."""
        doc = _make_todo_doc(todo_id=FAKE_TODO_ID)
        doc.trigger_subscriptions = [
            TriggerSubscription(
                trigger_name="gmail_new_message",
                action=SubscriptionAction.EXECUTE,
                resolution=SubscriptionResolution.ACCOUNT,
            )
        ]
        mock_todo_repo.get = AsyncMock(return_value=doc)
        order: list[str] = []

        async def _teardown(*_args: object, **_kwargs: object) -> int:
            order.append("teardown")
            return 1

        async def _delete(*_args: object, **_kwargs: object) -> bool:
            order.append("delete")
            return True

        mock_todo_repo.delete = AsyncMock(side_effect=_delete)
        teardown = AsyncMock(side_effect=_teardown)
        with patch("app.services.todos.todo_service.teardown_subscriptions", teardown):
            await TodoService.delete_todo(FAKE_TODO_ID, FAKE_USER_ID)

        assert order == ["teardown", "delete"]
        # The teardown must name this doc's own id/user and the delete reason —
        # a wrong id or reason unregisters nothing and leaks the trigger.
        teardown.assert_awaited_once_with(FAKE_TODO_ID, FAKE_USER_ID, reason="deleted")

    async def test_an_unsubscribed_todo_skips_teardown(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.get = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))
        mock_todo_repo.delete = AsyncMock(return_value=True)
        teardown = AsyncMock()
        with patch("app.services.todos.todo_service.teardown_subscriptions", teardown):
            await TodoService.delete_todo(FAKE_TODO_ID, FAKE_USER_ID)

        teardown.assert_not_awaited()

    async def test_the_todos_chat_goes_with_it(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, todo_chats
    ):
        """Its chat is reachable only from the todo, so once the todo goes it can never be opened again."""
        mock_todo_repo.get = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))
        mock_todo_repo.delete = AsyncMock(return_value=True)

        await TodoService.delete_todo(FAKE_TODO_ID, FAKE_USER_ID)

        todo_chats.assert_awaited_once_with(FAKE_USER_ID, [FAKE_TODO_ID])

    async def test_a_chat_that_cannot_be_deleted_keeps_the_todo_and_fails_the_delete(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, todo_chats
    ):
        """Regression: a failed chat delete was only logged, orphaning the chat and the user's follow-ups in it."""
        mock_todo_repo.get = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))
        mock_todo_repo.delete = AsyncMock(return_value=True)
        todo_chats.side_effect = RuntimeError("db is down")

        with pytest.raises(RuntimeError, match="db is down"):
            await TodoService.delete_todo(FAKE_TODO_ID, FAKE_USER_ID)

        # Still there, so a retry deletes both.
        mock_todo_repo.delete.assert_not_awaited()

    async def test_a_bulk_delete_whose_chats_cannot_be_deleted_keeps_the_todos(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, todo_chats
    ):
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[_make_todo_doc(todo_id="ca978112ca1bbdcafac231b3")]
        )
        mock_todo_repo.find_sub_todos = AsyncMock(return_value=[])
        mock_todo_repo.bulk_delete = AsyncMock(return_value=1)
        todo_chats.side_effect = RuntimeError("db is down")

        with pytest.raises(RuntimeError, match="db is down"):
            await TodoService.bulk_delete_todos(["ca978112ca1bbdcafac231b3"], FAKE_USER_ID)

        mock_todo_repo.bulk_delete.assert_not_awaited()


class TestDeletingAParentDeletesItsSubTodos:
    async def test_each_sub_todo_goes_through_the_single_delete_first(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        parent = _make_todo_doc(todo_id=_PARENT, vfs_path="/workspace/gaia-tasks/p")
        child = _make_todo_doc(todo_id=_CHILD, parent_todo_id=_PARENT, completed=True)
        docs = {_PARENT: parent, _CHILD: child}
        mock_todo_repo.get = AsyncMock(side_effect=lambda todo_id, user_id: docs.get(todo_id))
        mock_todo_repo.find_sub_todos = AsyncMock(
            side_effect=lambda user_id, parent_ids: [child] if parent_ids == [_PARENT] else []
        )

        await TodoService.delete_todo(_PARENT, FAKE_USER_ID)

        assert mock_todo_repo.delete.await_args_list == [
            call(_CHILD, user_id=FAKE_USER_ID),
            call(_PARENT, user_id=FAKE_USER_ID),
        ]
        assert mock_todo_repo.find_sub_todos.await_args_list == [
            call(FAKE_USER_ID, [_PARENT]),
            call(FAKE_USER_ID, [_CHILD]),
        ]

    async def test_a_bulk_delete_takes_the_selected_parents_sub_todos_with_it(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        child = _make_todo_doc(todo_id=_CHILD, parent_todo_id=_PARENT)
        mock_todo_repo.find_sub_todos = AsyncMock(return_value=[child])
        mock_todo_repo.bulk_delete = AsyncMock(return_value=2)

        await TodoService.bulk_delete_todos([_PARENT], FAKE_USER_ID)

        mock_todo_repo.find_sub_todos.assert_awaited_once_with(FAKE_USER_ID, [_PARENT])
        mock_todo_repo.bulk_delete.assert_awaited_once_with(FAKE_USER_ID, [_PARENT, _CHILD])

    async def test_the_agents_bulk_delete_takes_them_too(self, mock_bulk_repos):
        todo_repo, _ = mock_bulk_repos
        child = _make_todo_doc(todo_id=_CHILD, parent_todo_id=_PARENT)
        todo_repo.find_by_ids = AsyncMock(return_value=[_make_todo_doc(todo_id=_PARENT), child])
        todo_repo.find_sub_todos.return_value = [child]
        todo_repo.bulk_delete = AsyncMock(return_value=2)

        await bulk_service_delete_todos([_PARENT], FAKE_USER_ID)

        todo_repo.find_sub_todos.assert_awaited_once_with(FAKE_USER_ID, [_PARENT])
        todo_repo.find_by_ids.assert_awaited_once_with(FAKE_USER_ID, [_PARENT, _CHILD])
        todo_repo.bulk_delete.assert_awaited_once_with(FAKE_USER_ID, [_PARENT, _CHILD])


_TRACKED_PATH = "/workspace/gaia-tasks/x"
_COMPLETE_TRACKED = "app.services.todos.todo_service.complete_tracked_todo"


async def test_a_bulk_switch_to_now_releases_what_the_updated_todos_held(
    mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, monkeypatch: pytest.MonkeyPatch
):
    mock_todo_repo.find_by_ids = AsyncMock(return_value=[])
    mock_todo_repo.bulk_update = AsyncMock(return_value=2)
    release = AsyncMock()
    monkeypatch.setattr("app.services.briefing.held.release_held_items", release)
    req = BulkUpdateRequest(
        todo_ids=["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"],
        updates=TodoUpdateRequest(delivery=WorkflowDelivery.NOW),
    )

    await TodoService.bulk_update_todos(req, FAKE_USER_ID)

    release.assert_awaited_once_with(
        FAKE_USER_ID, source_ids=["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"]
    )


async def test_a_bulk_edit_of_only_the_due_date_embeds_no_todo_again(
    mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
):
    mock_todo_repo.find_by_ids = AsyncMock(
        return_value=[_make_todo_doc(todo_id="ca978112ca1bbdcafac231b3")]
    )
    mock_todo_repo.bulk_update = AsyncMock(return_value=1)
    req = BulkUpdateRequest(
        todo_ids=["ca978112ca1bbdcafac231b3"],
        updates=TodoUpdateRequest(due_date=datetime(2026, 12, 6, tzinfo=UTC)),
    )

    await TodoService.bulk_update_todos(req, FAKE_USER_ID)

    mock_vector_utils["store_embedding"].assert_not_awaited()


async def test_a_bulk_edit_of_a_title_embeds_each_todo_again(
    mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
):
    mock_todo_repo.find_by_ids = AsyncMock(
        return_value=[_make_todo_doc(todo_id="ca978112ca1bbdcafac231b3")]
    )
    mock_todo_repo.bulk_update = AsyncMock(return_value=1)
    req = BulkUpdateRequest(
        todo_ids=["ca978112ca1bbdcafac231b3"], updates=TodoUpdateRequest(title="new")
    )

    await TodoService.bulk_update_todos(req, FAKE_USER_ID)
    for _ in range(3):
        await asyncio.sleep(0)

    mock_vector_utils["store_embedding"].assert_awaited_once()


async def test_one_todos_failed_reindex_does_not_fail_or_warn_about_the_bulk_edit(
    mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
):
    mock_todo_repo.find_by_ids = AsyncMock(
        return_value=[
            _make_todo_doc(todo_id="ca978112ca1bbdcafac231b3"),
            _make_todo_doc(todo_id="3e23e8160039594a33894f65"),
        ]
    )
    mock_todo_repo.bulk_update = AsyncMock(return_value=2)
    mock_vector_utils["store_embedding"].side_effect = [RuntimeError("openai down"), None]
    req = BulkUpdateRequest(
        todo_ids=["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"],
        updates=TodoUpdateRequest(title="new"),
    )

    async with captured_wide_event() as event:
        result = await TodoService.bulk_update_todos(req, FAKE_USER_ID)
        for _ in range(3):
            await asyncio.sleep(0)

    assert result.success == ["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"]
    assert mock_vector_utils["store_embedding"].await_count == 2
    assert "warnings" not in event


class TestBulkUpdateCapturesWhatChanged:
    """Every bulk path (the web's bulk edit and bulk complete, the agent's bulk complete) captures here, once."""

    @pytest.mark.regression
    async def test_a_bulk_complete_through_the_bulk_edit_is_a_toggle_of_the_todos_written(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        """Regression: the bulk edit endpoint reported a completion as todos:updated, counting the ids sent."""
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[
                _make_todo_doc(todo_id="ca978112ca1bbdcafac231b3"),
                _make_todo_doc(todo_id="3e23e8160039594a33894f65"),
            ]
        )
        mock_todo_repo.bulk_update = AsyncMock(return_value=2)
        req = BulkUpdateRequest(
            todo_ids=[
                "ca978112ca1bbdcafac231b3",
                "3e23e8160039594a33894f65",
                "2e7d2c03a9507ae265ecf5b5",
            ],
            updates=TodoUpdateRequest(completed=True),
        )

        with patch("app.services.todos.todo_service.capture") as mock_capture:
            await TodoService.bulk_update_todos(req, FAKE_USER_ID)

        mock_capture.assert_called_once_with(
            UserId(FAKE_USER_ID), TodosToggled(completed=True, bulk_count=2)
        )

    @pytest.mark.regression
    async def test_a_bulk_edit_is_an_update_of_the_todos_written(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.bulk_update = AsyncMock(return_value=1)
        req = BulkUpdateRequest(
            todo_ids=["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"],
            updates=TodoUpdateRequest(priority=Priority.HIGH),
        )

        with patch("app.services.todos.todo_service.capture") as mock_capture:
            await TodoService.bulk_update_todos(req, FAKE_USER_ID)

        mock_capture.assert_called_once_with(UserId(FAKE_USER_ID), TodosUpdated(bulk_count=1))

    async def test_a_bulk_complete_of_only_already_completed_tracked_todos_is_not_captured(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        done = _make_todo_doc(
            todo_id="e3b98a4da31a127d4bde6e43", vfs_path=_TRACKED_PATH, completed=True
        )
        mock_todo_repo.find_by_ids = AsyncMock(return_value=[done])
        req = BulkUpdateRequest(
            todo_ids=["e3b98a4da31a127d4bde6e43"], updates=TodoUpdateRequest(completed=True)
        )

        with (
            patch(_COMPLETE_TRACKED, new_callable=AsyncMock, return_value=True),
            patch("app.services.todos.todo_service.capture") as mock_capture,
        ):
            await TodoService.bulk_update_todos(req, FAKE_USER_ID)

        mock_capture.assert_not_called()

    @pytest.mark.regression
    async def test_a_bulk_complete_naming_a_todo_twice_counts_it_once(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[_make_todo_doc(todo_id="ca978112ca1bbdcafac231b3")]
        )
        mock_todo_repo.bulk_update = AsyncMock(return_value=1)
        req = BulkUpdateRequest(
            todo_ids=["ca978112ca1bbdcafac231b3", "ca978112ca1bbdcafac231b3"],
            updates=TodoUpdateRequest(completed=True),
        )

        with patch("app.services.todos.todo_service.capture") as mock_capture:
            result = await TodoService.bulk_update_todos(req, FAKE_USER_ID)

        assert result.success == ["ca978112ca1bbdcafac231b3"]
        assert result.total == 1
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER_ID), TodosToggled(completed=True, bulk_count=1)
        )

    @pytest.mark.regression
    async def test_a_bulk_complete_with_another_field_captures_an_already_completed_todo(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        done = _make_todo_doc(
            todo_id="e3b98a4da31a127d4bde6e43", vfs_path=_TRACKED_PATH, completed=True
        )
        mock_todo_repo.find_by_ids = AsyncMock(return_value=[done])
        mock_todo_repo.bulk_update = AsyncMock(return_value=1)
        req = BulkUpdateRequest(
            todo_ids=["e3b98a4da31a127d4bde6e43"],
            updates=TodoUpdateRequest(completed=True, priority=Priority.HIGH),
        )

        with (
            patch(_COMPLETE_TRACKED, new_callable=AsyncMock, return_value=True),
            patch("app.services.todos.todo_service.capture") as mock_capture,
        ):
            await TodoService.bulk_update_todos(req, FAKE_USER_ID)

        mock_todo_repo.bulk_update.assert_awaited_once()
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER_ID), TodosToggled(completed=True, bulk_count=1)
        )

    async def test_a_bulk_edit_that_wrote_nothing_is_not_captured(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        """Regression: an empty bulk edit wrote nothing and was still captured as todos:updated."""
        req = BulkUpdateRequest(
            todo_ids=["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"],
            updates=TodoUpdateRequest(),
        )

        with patch("app.services.todos.todo_service.capture") as mock_capture:
            await TodoService.bulk_update_todos(req, FAKE_USER_ID)

        mock_capture.assert_not_called()


class TestBulkCompleteRunsTheTrackedLifecycle:
    """A bulk complete must close a tracked todo the way a single complete does: watches torn down, sub-todos completed."""

    async def test_a_tracked_todo_completes_through_its_lifecycle_and_plain_ones_in_bulk(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        tracked = _make_todo_doc(todo_id="e3b98a4da31a127d4bde6e43", vfs_path=_TRACKED_PATH)
        plain = _make_todo_doc(todo_id="148de9c5a7a44d19e56cd9ae")
        mock_todo_repo.find_by_ids = AsyncMock(return_value=[tracked, plain])
        mock_todo_repo.bulk_update = AsyncMock(return_value=1)
        req = BulkUpdateRequest(
            todo_ids=["e3b98a4da31a127d4bde6e43", "148de9c5a7a44d19e56cd9ae"],
            updates=TodoUpdateRequest(completed=True),
        )

        with patch(_COMPLETE_TRACKED, new_callable=AsyncMock, return_value=True) as complete:
            result = await TodoService.bulk_update_todos(req, FAKE_USER_ID)
            await asyncio.sleep(0)

        complete.assert_awaited_once_with(
            "e3b98a4da31a127d4bde6e43",
            FAKE_USER_ID,
            summary="Completed via bulk operation",
            by=TodoCompleter.USER,
        )
        assert last_await(mock_todo_repo.bulk_update).args[1] == ["148de9c5a7a44d19e56cd9ae"]
        assert sorted(result.success) == ["148de9c5a7a44d19e56cd9ae", "e3b98a4da31a127d4bde6e43"]
        assert mock_todo_repo.find_by_ids.await_args_list == [
            call(FAKE_USER_ID, ["e3b98a4da31a127d4bde6e43", "148de9c5a7a44d19e56cd9ae"]),
            call(FAKE_USER_ID, ["e3b98a4da31a127d4bde6e43", "148de9c5a7a44d19e56cd9ae"]),
        ]

    async def test_the_rest_of_the_update_still_reaches_the_tracked_todos(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        tracked = _make_todo_doc(todo_id="e3b98a4da31a127d4bde6e43", vfs_path=_TRACKED_PATH)
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[tracked, _make_todo_doc(todo_id="148de9c5a7a44d19e56cd9ae")]
        )
        mock_todo_repo.bulk_update = AsyncMock(return_value=1)
        req = BulkUpdateRequest(
            todo_ids=["e3b98a4da31a127d4bde6e43", "148de9c5a7a44d19e56cd9ae"],
            updates=TodoUpdateRequest(completed=True, priority=Priority.HIGH),
        )

        with patch(_COMPLETE_TRACKED, new_callable=AsyncMock, return_value=True):
            await TodoService.bulk_update_todos(req, FAKE_USER_ID)

        tracked_write, plain_write = mock_todo_repo.bulk_update.await_args_list
        assert tracked_write.args[:2] == (FAKE_USER_ID, ["e3b98a4da31a127d4bde6e43"])
        assert tracked_write.args[2].model_dump(exclude_unset=True) == {"priority": Priority.HIGH}
        assert plain_write.args[:2] == (FAKE_USER_ID, ["148de9c5a7a44d19e56cd9ae"])
        written = plain_write.args[2].model_dump(exclude_unset=True)
        assert written.pop("completed_at") is not None
        assert written == {
            "completed": True,
            "completed_by": TodoCompleter.USER,
            "priority": Priority.HIGH,
        }

    async def test_a_bulk_title_retitles_the_todos_chats_before_any_todo_is_written(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, retitled_chats
    ):
        mock_todo_repo.bulk_update = AsyncMock(return_value=2)
        retitled_chats.side_effect = RuntimeError("db is down")
        req = BulkUpdateRequest(
            todo_ids=["e3b98a4da31a127d4bde6e43", "u"], updates=TodoUpdateRequest(title="Renamed")
        )

        with pytest.raises(RuntimeError, match="db is down"):
            await TodoService.bulk_update_todos(req, FAKE_USER_ID)

        retitled_chats.assert_awaited_once_with(
            FAKE_USER_ID, ["e3b98a4da31a127d4bde6e43", "u"], "Renamed"
        )
        mock_todo_repo.bulk_update.assert_not_awaited()

    async def test_only_tracked_todos_means_no_plain_write(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[
                _make_todo_doc(todo_id="e3b98a4da31a127d4bde6e43", vfs_path=_TRACKED_PATH)
            ]
        )
        req = BulkUpdateRequest(
            todo_ids=["e3b98a4da31a127d4bde6e43"], updates=TodoUpdateRequest(completed=True)
        )

        with patch(_COMPLETE_TRACKED, new_callable=AsyncMock, return_value=True):
            result = await TodoService.bulk_update_todos(req, FAKE_USER_ID)

        mock_todo_repo.bulk_update.assert_not_awaited()
        assert result.success == ["e3b98a4da31a127d4bde6e43"]

    async def test_a_tracked_completion_that_fails_is_reported_and_the_rest_still_complete(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        docs = [
            _make_todo_doc(todo_id=i, vfs_path=_TRACKED_PATH)
            for i in ("628b49d96dcde97a430dd4f5", "c44474038d459e40e4714afe")
        ]
        mock_todo_repo.find_by_ids = AsyncMock(return_value=docs)
        req = BulkUpdateRequest(
            todo_ids=["628b49d96dcde97a430dd4f5", "c44474038d459e40e4714afe"],
            updates=TodoUpdateRequest(completed=True),
        )

        with (
            patch(
                _COMPLETE_TRACKED,
                new_callable=AsyncMock,
                side_effect=[RuntimeError("down"), True],
            ) as complete,
            patch("app.services.todos.todo_service.schedule_user_todos_sync") as sync,
        ):
            async with captured_wide_event() as event:
                result = await TodoService.bulk_update_todos(req, FAKE_USER_ID)

        assert (result.success, result.failed) == (
            ["c44474038d459e40e4714afe"],
            ["628b49d96dcde97a430dd4f5"],
        )
        assert [c.args[0] for c in complete.await_args_list] == [
            "628b49d96dcde97a430dd4f5",
            "c44474038d459e40e4714afe",
        ]
        assert event["errors"] == [
            {
                "msg": "todo.bulk_tracked_complete_failed",
                "todo_id": "628b49d96dcde97a430dd4f5",
                "error": "down",
                "error_type": "RuntimeError",
            }
        ]
        sync.assert_called_once_with(FAKE_USER_ID)


class TestBulkDeleteClosesTriggers:
    async def test_a_subscribed_todo_unregisters_before_the_bulk_delete(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        subscribed = _make_todo_doc(todo_id="ca978112ca1bbdcafac231b3", vfs_path=_TRACKED_PATH)
        subscribed.trigger_subscriptions = [
            TriggerSubscription(
                trigger_name="gmail_new_message",
                action=SubscriptionAction.EXECUTE,
                resolution=SubscriptionResolution.ACCOUNT,
            )
        ]
        order: list[str] = []
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[subscribed, _make_todo_doc(todo_id="3e23e8160039594a33894f65")]
        )

        async def _delete(*_args: object) -> int:
            order.append("delete")
            return 2

        async def _teardown(*_args: object, **_kwargs: object) -> int:
            order.append("teardown")
            return 1

        mock_todo_repo.bulk_delete = AsyncMock(side_effect=_delete)
        teardown = AsyncMock(side_effect=_teardown)
        with patch("app.services.todos.todo_service.teardown_subscriptions", teardown):
            await TodoService.bulk_delete_todos(
                ["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"], FAKE_USER_ID
            )

        assert order == ["teardown", "delete"]
        teardown.assert_awaited_once_with(
            "ca978112ca1bbdcafac231b3", FAKE_USER_ID, reason="bulk_deleted"
        )

    async def test_every_deleted_todos_chat_goes_with_it(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, todo_chats
    ):
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[
                _make_todo_doc(todo_id="ca978112ca1bbdcafac231b3"),
                _make_todo_doc(todo_id="3e23e8160039594a33894f65"),
            ]
        )
        mock_todo_repo.bulk_delete = AsyncMock(return_value=2)

        await TodoService.bulk_delete_todos(
            ["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"], FAKE_USER_ID
        )

        todo_chats.assert_awaited_once_with(
            FAKE_USER_ID, ["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"]
        )


class TestBulkOps:
    async def test_bulk_update_delegates(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.bulk_update = AsyncMock(return_value=2)
        doc_a = _make_todo_doc(todo_id="ca978112ca1bbdcafac231b3")
        doc_b = _make_todo_doc(todo_id="3e23e8160039594a33894f65")
        mock_todo_repo.find_by_ids = AsyncMock(return_value=[doc_a, doc_b])
        req = BulkUpdateRequest(
            todo_ids=["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"],
            updates=TodoUpdateRequest(completed=True),
        )
        result = await TodoService.bulk_update_todos(req, FAKE_USER_ID)
        for _ in range(3):
            await asyncio.sleep(0)
        assert result.total == 2
        mock_todo_repo.bulk_update.assert_awaited_once()
        # Every modified todo is re-indexed.
        assert mock_vector_utils["store_embedding"].await_args_list == [call(doc_a), call(doc_b)]

    async def test_a_bulk_move_to_a_project_the_user_lacks_writes_nothing(
        self, mock_todo_repo, mock_project_repo
    ):
        req = BulkUpdateRequest(
            todo_ids=["ca978112ca1bbdcafac231b3"],
            updates=TodoUpdateRequest(project_id=FAKE_PROJECT_ID),
        )

        with pytest.raises(ValueError) as raised:
            await TodoService.bulk_update_todos(req, FAKE_USER_ID)

        assert str(raised.value) == f"Project {FAKE_PROJECT_ID} not found"
        mock_project_repo.get.assert_awaited_once_with(FAKE_PROJECT_ID, user_id=FAKE_USER_ID)
        mock_todo_repo.bulk_update.assert_not_called()

    async def test_a_bulk_move_to_the_users_project_goes_through(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_project_repo.get = AsyncMock(
            return_value=_make_project_doc(project_id=FAKE_PROJECT_ID)
        )
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[_make_todo_doc(todo_id="ca978112ca1bbdcafac231b3")]
        )
        mock_todo_repo.bulk_update = AsyncMock(return_value=1)
        req = BulkUpdateRequest(
            todo_ids=["ca978112ca1bbdcafac231b3"],
            updates=TodoUpdateRequest(project_id=FAKE_PROJECT_ID),
        )

        result = await TodoService.bulk_update_todos(req, FAKE_USER_ID)

        assert result.success == ["ca978112ca1bbdcafac231b3"]

    async def test_bulk_update_refuses_to_link_a_workflow(self, mock_todo_repo, mock_project_repo):
        """A bulk update of workflow_id would bypass link_workflow's tracked-todo guard."""
        req = BulkUpdateRequest(
            todo_ids=["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"],
            updates=TodoUpdateRequest(workflow_id="wf1"),
        )
        with pytest.raises(AppError) as raised:
            await TodoService.bulk_update_todos(req, FAKE_USER_ID)
        assert raised.value.status_code == 400
        assert raised.value.message == "A workflow is linked one todo at a time, not in bulk"
        mock_todo_repo.bulk_update.assert_not_called()

    @pytest.mark.parametrize(
        ("existing_labels", "new_labels"),
        [
            ([], ["work", GAIA_TRACKED_LABEL]),  # would track a classic (maybe linked) todo
            ([GAIA_TRACKED_LABEL], ["work"]),  # would untrack a todo that keeps its canvas
        ],
    )
    async def test_bulk_update_refuses_to_change_whether_a_todo_is_tracked(
        self, mock_todo_repo, mock_project_repo, existing_labels, new_labels
    ):
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[
                _make_todo_doc(todo_id="ca978112ca1bbdcafac231b3", labels=existing_labels)
            ]
        )
        req = BulkUpdateRequest(
            todo_ids=["ca978112ca1bbdcafac231b3"], updates=TodoUpdateRequest(labels=new_labels)
        )
        with pytest.raises(AppError) as raised:
            await TodoService.bulk_update_todos(req, FAKE_USER_ID)
        assert raised.value.status_code == 400
        assert raised.value.message == "A label change cannot add or remove the tracked label"
        mock_todo_repo.find_by_ids.assert_awaited_once_with(
            FAKE_USER_ID, ["ca978112ca1bbdcafac231b3"]
        )
        mock_todo_repo.bulk_update.assert_not_called()

    async def test_bulk_update_may_relabel_tracked_todos_that_stay_tracked(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[
                _make_todo_doc(todo_id="ca978112ca1bbdcafac231b3", labels=[GAIA_TRACKED_LABEL])
            ]
        )
        mock_todo_repo.bulk_update = AsyncMock(return_value=1)
        labels = ["work", GAIA_TRACKED_LABEL]
        req = BulkUpdateRequest(
            todo_ids=["ca978112ca1bbdcafac231b3"], updates=TodoUpdateRequest(labels=labels)
        )
        await TodoService.bulk_update_todos(req, FAKE_USER_ID)
        assert last_await(mock_todo_repo.bulk_update).args[2].labels == labels

    async def test_bulk_update_holds_a_selected_tracked_todos_schedule_to_the_rule(
        self, mock_todo_repo, mock_project_repo
    ):
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[
                _make_todo_doc(todo_id="ca978112ca1bbdcafac231b3"),
                _make_todo_doc(todo_id="3e23e8160039594a33894f65", labels=[GAIA_TRACKED_LABEL]),
            ]
        )
        req = BulkUpdateRequest(
            todo_ids=["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"],
            updates=TodoUpdateRequest(recurrence="* * * * *"),
        )
        with pytest.raises(AppError) as refused:
            await TodoService.bulk_update_todos(req, FAKE_USER_ID)
        assert refused.value.status_code == 422
        assert refused.value.message == "Schedules can repeat at most once an hour."
        mock_todo_repo.find_by_ids.assert_awaited_once_with(
            FAKE_USER_ID, ["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"]
        )
        mock_todo_repo.bulk_update.assert_not_called()

    async def test_bulk_update_stores_plain_todos_display_recurrence_as_sent(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        rrule = "FREQ=WEEKLY;INTERVAL=1;BYDAY=MO,WE"
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[_make_todo_doc(todo_id="ca978112ca1bbdcafac231b3")]
        )
        mock_todo_repo.bulk_update = AsyncMock(return_value=1)
        req = BulkUpdateRequest(
            todo_ids=["ca978112ca1bbdcafac231b3"], updates=TodoUpdateRequest(recurrence=rrule)
        )
        await TodoService.bulk_update_todos(req, FAKE_USER_ID)
        assert last_await(mock_todo_repo.bulk_update).args[2].recurrence == rrule

    async def test_bulk_update_may_set_other_labels(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.bulk_update = AsyncMock(return_value=1)
        req = BulkUpdateRequest(
            todo_ids=["ca978112ca1bbdcafac231b3"], updates=TodoUpdateRequest(labels=["work"])
        )
        await TodoService.bulk_update_todos(req, FAKE_USER_ID)
        assert last_await(mock_todo_repo.bulk_update).args[2].labels == ["work"]

    async def test_bulk_update_no_fields_is_noop(self, mock_todo_repo, mock_project_repo):
        req = BulkUpdateRequest(todo_ids=["ca978112ca1bbdcafac231b3"], updates=TodoUpdateRequest())
        result = await TodoService.bulk_update_todos(req, FAKE_USER_ID)
        assert "No updates" in result.message
        mock_todo_repo.bulk_update.assert_not_called()

    async def test_bulk_delete_delegates(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.bulk_delete = AsyncMock(return_value=2)
        result = await TodoService.bulk_delete_todos(
            ["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"], FAKE_USER_ID
        )
        assert result.total == 2

    async def test_bulk_delete_captures_count(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.bulk_delete = AsyncMock(return_value=2)
        with patch("app.services.todos.todo_service.capture") as mock_capture:
            await TodoService.bulk_delete_todos(
                ["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"], FAKE_USER_ID
            )
        mock_capture.assert_called_once_with(UserId(FAKE_USER_ID), TodosDeleted(count=2))

    async def test_bulk_move_validates_project(self, mock_todo_repo, mock_project_repo):
        mock_project_repo.get = AsyncMock(return_value=None)
        with pytest.raises(ValueError, match="not found"):
            await TodoService.bulk_move_todos(
                BulkMoveRequest(todo_ids=["ca978112ca1bbdcafac231b3"], project_id=FAKE_PROJECT_ID),
                FAKE_USER_ID,
            )

    async def test_bulk_move_delegates(self, mock_todo_repo, mock_project_repo, mock_sync):
        mock_project_repo.get = AsyncMock(
            return_value=_make_project_doc(project_id=FAKE_PROJECT_ID)
        )
        mock_todo_repo.bulk_update = AsyncMock(return_value=1)
        result = await TodoService.bulk_move_todos(
            BulkMoveRequest(todo_ids=["ca978112ca1bbdcafac231b3"], project_id=FAKE_PROJECT_ID),
            FAKE_USER_ID,
        )
        assert "Moved 1" in result.message


# ===========================================================================
# ProjectService
# ===========================================================================


class TestProjectService:
    async def test_create_returns_response_with_count(self, mock_todo_repo, mock_project_repo):
        created = _make_project_doc(project_id=FAKE_PROJECT_ID, name="Work")
        mock_project_repo.create = AsyncMock(return_value=created)
        mock_todo_repo.count_in_project = AsyncMock(return_value=3)
        result = await ProjectService.create_project(ProjectCreate(name="Work"), FAKE_USER_ID)
        assert result.name == "Work"
        assert result.todo_count == 3

    async def test_list_maps_counts(self, mock_todo_repo, mock_project_repo):
        mock_project_repo.list_with_counts = AsyncMock(
            return_value=[_make_project_doc(name="A", todo_count=5)]
        )
        result = await ProjectService.list_projects(FAKE_USER_ID)
        assert result[0].todo_count == 5

    async def test_update_default_inbox_rejected(self, mock_todo_repo, mock_project_repo):
        mock_project_repo.get = AsyncMock(
            return_value=_make_project_doc(project_id=FAKE_INBOX_ID, is_default=True)
        )
        with pytest.raises(ValueError, match="Cannot update"):
            await ProjectService.update_project(
                FAKE_INBOX_ID, UpdateProjectRequest(name="x"), FAKE_USER_ID
            )

    async def test_update_not_found(self, mock_todo_repo, mock_project_repo):
        mock_project_repo.get = AsyncMock(return_value=None)
        with pytest.raises(ValueError, match="not found"):
            await ProjectService.update_project(
                FAKE_PROJECT_ID, UpdateProjectRequest(name="x"), FAKE_USER_ID
            )

    async def test_update_delegates(self, mock_todo_repo, mock_project_repo):
        existing = _make_project_doc(project_id=FAKE_PROJECT_ID, name="Old")
        mock_project_repo.get = AsyncMock(return_value=existing)
        mock_project_repo.update = AsyncMock(
            return_value=_make_project_doc(project_id=FAKE_PROJECT_ID, name="New")
        )
        result = await ProjectService.update_project(
            FAKE_PROJECT_ID, UpdateProjectRequest(name="New"), FAKE_USER_ID
        )
        assert result.name == "New"

    async def test_delete_default_inbox_rejected(self, mock_todo_repo, mock_project_repo):
        mock_project_repo.get = AsyncMock(
            return_value=_make_project_doc(project_id=FAKE_INBOX_ID, is_default=True)
        )
        with pytest.raises(ValueError, match="Cannot delete"):
            await ProjectService.delete_project(FAKE_INBOX_ID, FAKE_USER_ID)

    async def test_delete_moves_todos_to_inbox(self, mock_todo_repo, mock_project_repo):
        mock_project_repo.get = AsyncMock(
            return_value=_make_project_doc(project_id=FAKE_PROJECT_ID)
        )
        await ProjectService.delete_project(FAKE_PROJECT_ID, FAKE_USER_ID)
        mock_todo_repo.move_todos_to_project.assert_awaited_once_with(
            FAKE_USER_ID, FAKE_PROJECT_ID, FAKE_INBOX_ID
        )
        mock_project_repo.delete.assert_awaited_once_with(FAKE_PROJECT_ID, user_id=FAKE_USER_ID)


class TestProjectServiceWrites:
    async def test_create_stores_the_request_as_a_non_default_project(
        self, mock_todo_repo, mock_project_repo
    ):
        mock_project_repo.create = AsyncMock(
            return_value=_make_project_doc(project_id=FAKE_PROJECT_ID, name="Work")
        )
        mock_todo_repo.count_in_project = AsyncMock(return_value=0)

        await ProjectService.create_project(
            ProjectCreate(name="Work", description="Client work", color="#ff0000"),
            FAKE_USER_ID,
        )

        mock_project_repo.get_or_create_inbox.assert_awaited_once_with(FAKE_USER_ID)
        stored = last_await(mock_project_repo.create).args[0]
        assert (
            stored.user_id,
            stored.name,
            stored.description,
            stored.color,
            stored.is_default,
        ) == (FAKE_USER_ID, "Work", "Client work", "#ff0000", False)

    async def test_delete_looks_up_the_inbox_of_the_deleting_user(
        self, mock_todo_repo, mock_project_repo
    ):
        mock_project_repo.get = AsyncMock(
            return_value=_make_project_doc(project_id=FAKE_PROJECT_ID)
        )

        await ProjectService.delete_project(FAKE_PROJECT_ID, FAKE_USER_ID)

        mock_project_repo.get_or_create_inbox.assert_awaited_once_with(FAKE_USER_ID)


class TestUserTodoCounts:
    async def test_inbox_counts_come_from_the_users_inbox(
        self, mock_todo_repo: MagicMock, mock_project_repo: MagicMock
    ) -> None:
        mock_todo_repo.compute_counts = AsyncMock(return_value=TodoCounts(inbox=4))

        assert await user_todo_counts(FAKE_USER_ID, _WINDOW) == TodoCounts(inbox=4)

        mock_project_repo.get_default_inbox.assert_awaited_once_with(FAKE_USER_ID)
        mock_todo_repo.compute_counts.assert_awaited_once_with(
            user_id=FAKE_USER_ID, inbox_project_id=FAKE_INBOX_ID, window=_WINDOW
        )

    async def test_a_user_without_an_inbox_counts_against_no_project(
        self, mock_todo_repo: MagicMock, mock_project_repo: MagicMock
    ) -> None:
        mock_project_repo.get_default_inbox = AsyncMock(return_value=None)
        mock_todo_repo.compute_counts = AsyncMock(return_value=TodoCounts())

        await user_todo_counts(FAKE_USER_ID, _WINDOW)

        mock_todo_repo.compute_counts.assert_awaited_once_with(
            user_id=FAKE_USER_ID, inbox_project_id=NO_INBOX_PROJECT_ID, window=_WINDOW
        )


class TestProjectCompletion:
    def test_a_project_with_no_pending_todos_is_complete(self) -> None:
        stats = TodoStats(by_project={"done": 4, "half": 2}, pending_by_project={"half": 1})

        assert project_completion(stats) == {"done": 100, "half": 50}

    def test_a_single_todo_project_counts_and_an_empty_one_is_skipped(self) -> None:
        stats = TodoStats(by_project={"one": 1, "empty": 0}, pending_by_project={"one": 1})

        assert project_completion(stats) == {"one": 0}


class TestEveryProjectLookupIsTheUsersOwn:
    """Each project check reads this user's project by its id; any other read finds nothing."""

    @pytest.fixture
    def work(self, mock_project_repo) -> ProjectDocument:
        work = _make_project_doc(project_id=FAKE_PROJECT_ID, name="Work")

        async def owned(project_id: str, *, user_id: str) -> ProjectDocument | None:
            return work if (project_id, user_id) == (FAKE_PROJECT_ID, FAKE_USER_ID) else None

        mock_project_repo.get = AsyncMock(side_effect=owned)
        return work

    async def test_require_project_returns_the_users_project(self, mock_project_repo, work):
        assert await require_project(FAKE_USER_ID, FAKE_PROJECT_ID) is work

    async def test_require_project_refuses_another_users_project(self, mock_project_repo, work):
        with pytest.raises(ValueError) as raised:
            await require_project(UNKNOWN_USER_ID, FAKE_PROJECT_ID)

        assert str(raised.value) == f"Project {FAKE_PROJECT_ID} not found"

    async def test_a_todo_is_created_in_the_users_project(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, work
    ):
        mock_todo_repo.create = AsyncMock(return_value=_make_todo_doc(project_id=FAKE_PROJECT_ID))

        await TodoService.create_todo(
            TodoModel(title="Buy milk", project_id=FAKE_PROJECT_ID), FAKE_USER_ID
        )

        mock_todo_repo.create.assert_awaited_once()

    async def test_a_todo_moves_into_the_users_project(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, work
    ):
        moved = _make_todo_doc(todo_id=FAKE_TODO_ID, project_id=FAKE_PROJECT_ID)
        mock_todo_repo.update = AsyncMock(return_value=moved)

        result = await TodoService.update_todo(
            FAKE_TODO_ID, TodoUpdateRequest(project_id=FAKE_PROJECT_ID), FAKE_USER_ID
        )

        assert result.project_id == FAKE_PROJECT_ID

    async def test_a_bulk_move_goes_into_the_users_project(
        self, mock_todo_repo, mock_project_repo, mock_sync, work
    ):
        mock_todo_repo.bulk_update = AsyncMock(return_value=1)

        result = await TodoService.bulk_move_todos(
            BulkMoveRequest(todo_ids=["ca978112ca1bbdcafac231b3"], project_id=FAKE_PROJECT_ID),
            FAKE_USER_ID,
        )

        assert "Moved 1" in result.message

    async def test_the_users_project_is_renamed(self, mock_todo_repo, mock_project_repo, work):
        mock_project_repo.update = AsyncMock(
            return_value=_make_project_doc(project_id=FAKE_PROJECT_ID, name="New")
        )

        result = await ProjectService.update_project(
            FAKE_PROJECT_ID, UpdateProjectRequest(name="New"), FAKE_USER_ID
        )

        assert result.name == "New"

    async def test_the_users_project_is_deleted(self, mock_todo_repo, mock_project_repo, work):
        await ProjectService.delete_project(FAKE_PROJECT_ID, FAKE_USER_ID)

        mock_project_repo.delete.assert_awaited_once_with(FAKE_PROJECT_ID, user_id=FAKE_USER_ID)


# ===========================================================================
# Compatibility wrappers
# ===========================================================================


class TestCompatibilityWrappers:
    async def test_get_todo_wrapper(self, mock_todo_repo, mock_project_repo):
        mock_todo_repo.get = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))
        result = await get_todo(FAKE_TODO_ID, FAKE_USER_ID)
        assert result.id == FAKE_TODO_ID

    async def test_get_all_projects_wrapper(self, mock_todo_repo, mock_project_repo):
        mock_project_repo.list_with_counts = AsyncMock(
            return_value=[_make_project_doc(name="A", todo_count=1)]
        )
        result = await get_all_projects(FAKE_USER_ID)
        assert result[0].name == "A"

    async def test_create_project_wrapper(self, mock_todo_repo, mock_project_repo):
        mock_project_repo.create = AsyncMock(return_value=_make_project_doc(name="Work"))
        result = await create_project(ProjectCreate(name="Work"), FAKE_USER_ID)
        assert result.name == "Work"

    async def test_update_project_wrapper(self, mock_todo_repo, mock_project_repo):
        mock_project_repo.get = AsyncMock(
            return_value=_make_project_doc(project_id=FAKE_PROJECT_ID)
        )
        mock_project_repo.update = AsyncMock(
            return_value=_make_project_doc(project_id=FAKE_PROJECT_ID, name="New")
        )
        result = await update_project(
            FAKE_PROJECT_ID, UpdateProjectRequest(name="New"), FAKE_USER_ID
        )
        assert result.name == "New"

    async def test_delete_project_wrapper(self, mock_todo_repo, mock_project_repo):
        mock_project_repo.get = AsyncMock(
            return_value=_make_project_doc(project_id=FAKE_PROJECT_ID)
        )
        await delete_project(FAKE_PROJECT_ID, FAKE_USER_ID)
        mock_project_repo.delete.assert_awaited_once()

    async def test_get_all_todos_wrapper(
        self, mock_todo_repo, mock_project_repo, mock_workflow_repo
    ):
        mock_todo_repo.list_page = AsyncMock(
            return_value=TodoPage(items=[_make_todo_doc()], total=1)
        )
        result = await get_all_todos(FAKE_USER_ID)
        assert len(result) == 1


# ===========================================================================
# todo_bulk_service
# ===========================================================================


@pytest.fixture
def mock_bulk_repos(mock_vector_utils, mock_sync):
    # The agent's bulk complete/delete run through TodoService: one repository for both modules.
    todo_repo = MagicMock()
    todo_repo.find_by_ids = AsyncMock(return_value=[])
    todo_repo.bulk_update = AsyncMock(return_value=0)
    todo_repo.bulk_delete = AsyncMock(return_value=0)
    todo_repo.find_sub_todos = AsyncMock(return_value=[])
    with (
        patch("app.services.todos.todo_service.todo_repository", todo_repo),
        patch("app.services.todos.todo_bulk_service.todo_repository", todo_repo),
        patch("app.services.todos.todo_bulk_service.project_repository") as project_repo,
    ):
        project_repo.get = AsyncMock(return_value=None)
        yield todo_repo, project_repo


class TestBulkServiceComplete:
    async def test_completes_plain_todos(self, mock_bulk_repos):
        todo_repo, _ = mock_bulk_repos
        ids = ["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"]
        todo_repo.find_by_ids = AsyncMock(
            return_value=[
                _make_todo_doc(todo_id="ca978112ca1bbdcafac231b3"),
                _make_todo_doc(todo_id="3e23e8160039594a33894f65"),
            ]
        )
        todo_repo.bulk_update = AsyncMock(return_value=2)
        result = await bulk_complete_todos(ids, FAKE_USER_ID)
        assert [todo.id for todo in result.todos] == [
            "ca978112ca1bbdcafac231b3",
            "3e23e8160039594a33894f65",
        ]
        assert result.failed == []

    async def test_a_tracked_todo_that_fails_is_named_and_not_returned_as_done(
        self, mock_bulk_repos
    ):
        todo_repo, _ = mock_bulk_repos
        docs = [
            _make_todo_doc(todo_id="ca978112ca1bbdcafac231b3", vfs_path="file:///a"),
            _make_todo_doc(todo_id="3e23e8160039594a33894f65", vfs_path="file:///b"),
        ]
        todo_repo.find_by_ids = AsyncMock(
            side_effect=lambda _user, ids: [doc for doc in docs if doc.id in ids]
        )
        with patch(
            _COMPLETE_TRACKED, new_callable=AsyncMock, side_effect=[RuntimeError("down"), True]
        ):
            result = await bulk_complete_todos(
                ["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"], FAKE_USER_ID
            )

        assert [todo.id for todo in result.todos] == ["3e23e8160039594a33894f65"]
        assert result.failed == ["ca978112ca1bbdcafac231b3"]
        assert todo_repo.find_by_ids.await_args == call(FAKE_USER_ID, ["3e23e8160039594a33894f65"])

    async def test_captures_completed_count(self, mock_bulk_repos):
        todo_repo, _ = mock_bulk_repos
        todo_repo.find_by_ids = AsyncMock(
            return_value=[
                _make_todo_doc(todo_id="ca978112ca1bbdcafac231b3"),
                _make_todo_doc(todo_id="3e23e8160039594a33894f65"),
            ]
        )
        todo_repo.bulk_update = AsyncMock(return_value=2)
        with patch("app.services.todos.todo_service.capture") as mock_capture:
            await bulk_complete_todos(
                ["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"], FAKE_USER_ID
            )
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER_ID), TodosToggled(completed=True, bulk_count=2)
        )

    async def test_captures_completed_count_with_tracked_todos(self, mock_bulk_repos):
        """Tracked todos count through their completion lifecycle — the reported count is modified + tracked, not a plain update count."""
        todo_repo, _ = mock_bulk_repos
        todo_repo.find_by_ids = AsyncMock(
            return_value=[
                _make_todo_doc(todo_id="ca978112ca1bbdcafac231b3"),
                _make_todo_doc(todo_id="3e23e8160039594a33894f65", vfs_path="file:///x"),
            ]
        )
        todo_repo.bulk_update = AsyncMock(return_value=1)
        with (
            patch("app.services.todos.todo_service.capture") as mock_capture,
            patch(_COMPLETE_TRACKED, new_callable=AsyncMock) as mock_tracked,
        ):
            await bulk_complete_todos(
                ["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"], FAKE_USER_ID
            )
        mock_tracked.assert_awaited_once_with(
            "3e23e8160039594a33894f65",
            FAKE_USER_ID,
            summary="Completed via bulk operation",
            by=TodoCompleter.USER,
        )
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER_ID), TodosToggled(completed=True, bulk_count=2)
        )

    async def test_no_todos_raises_404(self, mock_bulk_repos):
        todo_repo, _ = mock_bulk_repos
        todo_repo.find_by_ids = AsyncMock(return_value=[])
        with pytest.raises(HTTPException) as exc:
            await bulk_complete_todos(["ca978112ca1bbdcafac231b3"], FAKE_USER_ID)
        assert exc.value.status_code == 404


class TestBulkServiceMove:
    async def test_missing_project_raises_404(self, mock_bulk_repos):
        _, project_repo = mock_bulk_repos
        project_repo.get = AsyncMock(return_value=None)
        with pytest.raises(HTTPException) as exc:
            await bulk_service_move_todos(
                ["ca978112ca1bbdcafac231b3"], FAKE_PROJECT_ID, FAKE_USER_ID
            )
        assert exc.value.status_code == 404

    async def test_moves(self, mock_bulk_repos):
        todo_repo, project_repo = mock_bulk_repos
        project_repo.get = AsyncMock(return_value=_make_project_doc(project_id=FAKE_PROJECT_ID))
        todo_repo.bulk_update = AsyncMock(return_value=1)
        todo_repo.find_by_ids = AsyncMock(
            return_value=[_make_todo_doc(todo_id="ca978112ca1bbdcafac231b3")]
        )
        result = await bulk_service_move_todos(
            ["ca978112ca1bbdcafac231b3"], FAKE_PROJECT_ID, FAKE_USER_ID
        )
        assert len(result) == 1


class TestBulkServiceDelete:
    async def test_deletes(self, mock_bulk_repos):
        todo_repo, _ = mock_bulk_repos
        todo_repo.find_by_ids = AsyncMock(
            return_value=[_make_todo_doc(todo_id="ca978112ca1bbdcafac231b3")]
        )
        todo_repo.bulk_delete = AsyncMock(return_value=1)
        await bulk_service_delete_todos(["ca978112ca1bbdcafac231b3"], FAKE_USER_ID)
        todo_repo.bulk_delete.assert_awaited_once()

    async def test_captures_deleted_count(self, mock_bulk_repos):
        todo_repo, _ = mock_bulk_repos
        todo_repo.find_by_ids = AsyncMock(
            return_value=[
                _make_todo_doc(todo_id="ca978112ca1bbdcafac231b3"),
                _make_todo_doc(todo_id="3e23e8160039594a33894f65"),
            ]
        )
        todo_repo.bulk_delete = AsyncMock(return_value=2)
        with patch("app.services.todos.todo_service.capture") as mock_capture:
            await bulk_service_delete_todos(
                ["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"], FAKE_USER_ID
            )
        mock_capture.assert_called_once_with(UserId(FAKE_USER_ID), TodosDeleted(count=2))

    async def test_no_matching_todo_is_reported_as_failed(self, mock_bulk_repos):
        """Unknown ids come back named in failed for the agent to correct, not as an HTTP 404."""
        todo_repo, _ = mock_bulk_repos
        todo_repo.find_by_ids = AsyncMock(return_value=[])
        todo_repo.bulk_delete = AsyncMock(return_value=0)

        result = await bulk_service_delete_todos(["ca978112ca1bbdcafac231b3"], FAKE_USER_ID)

        assert result.success == []
        assert result.failed == ["ca978112ca1bbdcafac231b3"]

    async def test_subscribed_todo_tears_down_before_delete(self, mock_bulk_repos):
        """Teardown must use the deleted doc's own id/user and the bulk-delete reason — once gone, a wrong id or reason leaks the trigger."""
        todo_repo, _ = mock_bulk_repos
        subscribed = _make_todo_doc(todo_id="ca978112ca1bbdcafac231b3")
        subscribed.trigger_subscriptions = [
            TriggerSubscription(
                trigger_name="gmail_new_message",
                action=SubscriptionAction.EXECUTE,
                resolution=SubscriptionResolution.ACCOUNT,
            )
        ]
        plain = _make_todo_doc(todo_id="3e23e8160039594a33894f65")
        todo_repo.find_by_ids = AsyncMock(return_value=[subscribed, plain])
        todo_repo.bulk_delete = AsyncMock(return_value=2)
        teardown = AsyncMock(return_value=1)
        with patch("app.services.todos.todo_service.teardown_subscriptions", teardown):
            await bulk_service_delete_todos(
                ["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"], FAKE_USER_ID
            )
        # Only the subscribed doc tears down, and with its exact id/user/reason.
        teardown.assert_awaited_once_with(
            "ca978112ca1bbdcafac231b3", FAKE_USER_ID, reason="bulk_deleted"
        )


class TestTodoUpdateCannotLinkAWorkflow:
    def test_the_generic_update_rejects_workflow_id(self):
        """Only link_workflow may write workflow_id, so it cannot bypass the tracked-todo guard."""
        with pytest.raises(ValidationError):
            unchecked(TodoUpdate)(workflow_id="wf1")


class TestReopenUnderItsParent:
    """A sub-todo reopened under a completed parent would run outside the parent's cascade."""

    @staticmethod
    def _family(parent_completed: bool) -> list[TodoDocument]:
        parent = _make_todo_doc(todo_id=_PARENT, completed=parent_completed)
        child = _make_todo_doc(todo_id=FAKE_TODO_ID, completed=True, parent_todo_id=_PARENT)
        return [child, parent]

    def _repo_answering(self, repo: MagicMock, family: list[TodoDocument]) -> None:
        repo.find_by_ids = AsyncMock(
            side_effect=lambda user, ids: (
                [doc for doc in family if doc.id in ids] if user == FAKE_USER_ID else []
            )
        )

    async def test_a_single_reopen_is_refused_and_writes_nothing(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        self._repo_answering(mock_todo_repo, self._family(parent_completed=True))

        with pytest.raises(SubTodoParentError) as refused:
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(completed=False), FAKE_USER_ID
            )

        assert refused.value.message == (
            f"Sub-todo {FAKE_TODO_ID} cannot reopen while its parent is completed; "
            "reopen the parent first."
        )
        mock_todo_repo.update.assert_not_awaited()

    async def test_a_bulk_reopen_is_refused_and_writes_nothing(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        sibling = _make_todo_doc(
            todo_id="7d10de8554ed5ca40f9d0f0e", completed=True, parent_todo_id=_PARENT
        )
        self._repo_answering(mock_todo_repo, [*self._family(parent_completed=True), sibling])

        with pytest.raises(SubTodoParentError) as refused:
            await TodoService.bulk_update_todos(
                BulkUpdateRequest(
                    todo_ids=[FAKE_TODO_ID, "7d10de8554ed5ca40f9d0f0e"],
                    updates=TodoUpdateRequest(completed=False),
                ),
                FAKE_USER_ID,
            )

        assert refused.value.message.startswith(
            f"Sub-todo {FAKE_TODO_ID}, 7d10de8554ed5ca40f9d0f0e cannot reopen"
        )

        mock_todo_repo.bulk_update.assert_not_awaited()

    async def test_under_an_open_parent_the_reopen_goes_through(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        self._repo_answering(mock_todo_repo, self._family(parent_completed=False))
        mock_todo_repo.update = AsyncMock(return_value=self._family(False)[0])
        mock_todo_repo.get = AsyncMock(return_value=mock_todo_repo.update.return_value)

        await TodoService.update_todo(
            FAKE_TODO_ID, TodoUpdateRequest(completed=False), FAKE_USER_ID
        )

        mock_todo_repo.update.assert_awaited_once()


class TestReopenOfATakenRef:
    """Reopening a todo whose outside object already has an open todo is a named conflict."""

    async def test_update_names_the_open_todo_holding_the_ref(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        reopened = _make_todo_doc(todo_id=FAKE_TODO_ID, completed=True)
        reopened.external_ref = _THREAD
        holder = _make_todo_doc(title="Reply to Sam")
        mock_todo_repo.get = AsyncMock(return_value=reopened)
        mock_todo_repo.update = AsyncMock(side_effect=AlreadyExistsError("E11000"))
        mock_todo_repo.find_open_by_external_ref = AsyncMock(return_value=holder)

        with pytest.raises(ExternalRefTakenError) as raised:
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(completed=False), FAKE_USER_ID
            )

        assert raised.value.existing is holder
        assert raised.value.status_code == 409
        assert holder.id in raised.value.message and "Reply to Sam" in raised.value.message
        mock_todo_repo.find_open_by_external_ref.assert_awaited_once_with(FAKE_USER_ID, _THREAD)
        mock_todo_repo.update.assert_awaited_once_with(
            FAKE_TODO_ID,
            user_id=FAKE_USER_ID,
            update=TodoUpdate(completed=False, completed_at=None, completed_by=None),
        )
        mock_todo_repo.get.assert_awaited_once_with(FAKE_TODO_ID, user_id=FAKE_USER_ID)

    async def test_an_update_rejected_with_no_open_holder_is_not_disguised(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        reopened = _make_todo_doc(todo_id=FAKE_TODO_ID, completed=True)
        reopened.external_ref = _THREAD
        mock_todo_repo.get = AsyncMock(return_value=reopened)
        mock_todo_repo.update = AsyncMock(side_effect=AlreadyExistsError("E11000"))
        mock_todo_repo.find_open_by_external_ref = AsyncMock(return_value=None)

        with pytest.raises(AlreadyExistsError):
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(completed=False), FAKE_USER_ID
            )

    async def test_bulk_reopen_is_refused_before_any_write(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        reopened = _make_todo_doc(todo_id="3e23e8160039594a33894f65", completed=True)
        reopened.external_ref = _THREAD
        holder = _make_todo_doc(title="Reply to Sam")
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[
                _make_todo_doc(todo_id="ca978112ca1bbdcafac231b3", completed=True),
                reopened,
            ]
        )
        mock_todo_repo.find_open_by_external_ref = AsyncMock(return_value=holder)

        with pytest.raises(ExternalRefTakenError) as raised:
            await TodoService.bulk_update_todos(
                BulkUpdateRequest(
                    todo_ids=["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"],
                    updates=TodoUpdateRequest(completed=False),
                ),
                FAKE_USER_ID,
            )

        assert raised.value.existing is holder
        mock_todo_repo.bulk_update.assert_not_awaited()
        # One read checks the parents, one checks the refs; neither writes.
        assert (
            mock_todo_repo.find_by_ids.await_args_list
            == [call(FAKE_USER_ID, ["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"])] * 2
        )
        mock_todo_repo.find_open_by_external_ref.assert_awaited_once_with(FAKE_USER_ID, _THREAD)

    async def test_bulk_reopen_of_free_refs_writes(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        reopened = _make_todo_doc(todo_id="3e23e8160039594a33894f65", completed=True)
        reopened.external_ref = _THREAD
        mock_todo_repo.find_by_ids = AsyncMock(return_value=[reopened])
        mock_todo_repo.find_open_by_external_ref = AsyncMock(return_value=None)
        mock_todo_repo.bulk_update = AsyncMock(return_value=1)

        with patch(_REGISTER, new_callable=AsyncMock, side_effect=_registered):
            await TodoService.bulk_update_todos(
                BulkUpdateRequest(
                    todo_ids=["3e23e8160039594a33894f65"],
                    updates=TodoUpdateRequest(completed=False),
                ),
                FAKE_USER_ID,
            )

        mock_todo_repo.bulk_update.assert_awaited_once_with(
            FAKE_USER_ID, ["3e23e8160039594a33894f65"], TodoUpdate(completed=False)
        )

    async def test_an_open_todo_in_a_bulk_reopen_is_not_its_own_conflict(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        """The open todo holding a ref is found by it; only a completed one can be refused."""
        already_open = _make_todo_doc(todo_id="3e23e8160039594a33894f65")
        already_open.external_ref = _THREAD
        mock_todo_repo.find_by_ids = AsyncMock(return_value=[already_open])
        mock_todo_repo.find_open_by_external_ref = AsyncMock(return_value=already_open)
        mock_todo_repo.bulk_update = AsyncMock(return_value=0)

        await TodoService.bulk_update_todos(
            BulkUpdateRequest(
                todo_ids=["3e23e8160039594a33894f65"], updates=TodoUpdateRequest(completed=False)
            ),
            FAKE_USER_ID,
        )

        mock_todo_repo.bulk_update.assert_awaited_once()

    async def test_a_bulk_write_that_loses_the_race_is_still_named(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        """Another reopen can take the ref between the check and the write."""
        reopened = _make_todo_doc(todo_id="3e23e8160039594a33894f65", completed=True)
        reopened.external_ref = _THREAD
        holder = _make_todo_doc(title="Reply to Sam")
        mock_todo_repo.find_by_ids = AsyncMock(return_value=[reopened])
        mock_todo_repo.find_open_by_external_ref = AsyncMock(side_effect=[None, holder])
        mock_todo_repo.bulk_update = AsyncMock(side_effect=AlreadyExistsError("E11000"))

        created: list[TriggerSubscription] = []

        async def register(
            *, trigger_name: str, conditions: list[SubscriptionCondition], **rest: object
        ) -> tuple[TriggerSubscription, None, bool]:
            subscription, outcome, created_flag = await _registered(
                trigger_name=trigger_name, conditions=conditions, **rest
            )
            created.append(subscription)
            return subscription, outcome, created_flag

        with (
            patch(_REGISTER, new_callable=AsyncMock, side_effect=register),
            patch(_UNREGISTER, new_callable=AsyncMock) as unregister,
            pytest.raises(ExternalRefTakenError) as raised,
        ):
            await TodoService.bulk_update_todos(
                BulkUpdateRequest(
                    todo_ids=["3e23e8160039594a33894f65"],
                    updates=TodoUpdateRequest(completed=False),
                ),
                FAKE_USER_ID,
            )

        assert raised.value.existing is holder
        assert (
            mock_todo_repo.find_by_ids.await_args_list
            == [call(FAKE_USER_ID, ["3e23e8160039594a33894f65"])] * 4
        )
        assert len(created) == 2
        assert unregister.await_args_list == [
            call("3e23e8160039594a33894f65", FAKE_USER_ID, sub.id) for sub in created
        ]
        assert mock_todo_repo.find_open_by_external_ref.await_args_list == [
            call(FAKE_USER_ID, _THREAD),
            call(FAKE_USER_ID, _THREAD),
        ]

    async def test_a_bulk_write_that_fails_for_another_reason_propagates(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        failure = RepositoryError("BulkWriteError: batch op errors occurred")
        mock_todo_repo.bulk_update = AsyncMock(side_effect=failure)

        with pytest.raises(RepositoryError) as raised:
            await TodoService.bulk_update_todos(
                BulkUpdateRequest(
                    todo_ids=["3e23e8160039594a33894f65"],
                    updates=TodoUpdateRequest(completed=False),
                ),
                FAKE_USER_ID,
            )

        assert raised.value is failure


@pytest.fixture
def reopen_seams() -> Iterator[SimpleNamespace]:
    """Patch what a landed reopen does to a tracked todo: activity entry, re-arm and sync."""
    with (
        patch(
            "app.services.todos.todo_service.record_todo_activity", new_callable=AsyncMock
        ) as record,
        patch(
            "app.services.tracked_todo_service.TrackedTodoService.rearm_reopened",
            new_callable=AsyncMock,
        ) as rearm,
        patch("app.services.todos.todo_service.schedule_gaia_tasks_sync") as sync,
    ):
        yield SimpleNamespace(record=record, rearm=rearm, sync=sync)


def _tracked(todo_id: str, *, completed: bool) -> TodoDocument:
    return _make_todo_doc(
        todo_id=todo_id,
        completed=completed,
        labels=[GAIA_TRACKED_LABEL],
        vfs_path=f"/workspace/gaia-tasks/{todo_id}",
    )


class TestAReopenedTrackedTodoIsOpenAgain:
    """Completion logged the todo; a reopen logs it open again."""

    async def test_unticking_a_tracked_todo_logs_the_reopen_and_shows_its_canvas_again(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, reopen_seams
    ):
        done = _tracked(FAKE_TODO_ID, completed=True)
        mock_todo_repo.find_by_ids = AsyncMock(return_value=[done])
        mock_todo_repo.update = AsyncMock(return_value=_tracked(FAKE_TODO_ID, completed=False))
        mock_todo_repo.get = AsyncMock(return_value=mock_todo_repo.update.return_value)

        await TodoService.update_todo(
            FAKE_TODO_ID, TodoUpdateRequest(completed=False), FAKE_USER_ID
        )

        reopen_seams.record.assert_awaited_once_with(
            FAKE_TODO_ID, FAKE_USER_ID, TodoActivityEvent.REOPENED, {"by": "user"}
        )
        # Completing ended its schedule, so the reopen gives it one back.
        reopen_seams.rearm.assert_awaited_once_with(FAKE_USER_ID, [FAKE_TODO_ID])
        reopen_seams.sync.assert_called_once_with(FAKE_USER_ID)

    async def test_reopening_a_mail_thread_restarts_its_quiet_week_on_every_path(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, reopen_seams
    ):
        """Regression: only the agent's create path reset a reopened thread's expiry, so the app's untick expired it at once."""
        thread = _tracked(FAKE_TODO_ID, completed=True).model_copy(
            update={"external_ref": ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t-1")}
        )
        mock_todo_repo.find_by_ids = AsyncMock(return_value=[thread])
        mock_todo_repo.find_open_by_external_ref = AsyncMock(return_value=None)
        mock_todo_repo.update = AsyncMock(
            return_value=thread.model_copy(update={"completed": False})
        )
        now = datetime(2026, 12, 14, 9, tzinfo=UTC)
        refreshed = thread.model_copy(
            update={"completed": False, "expires_at": now + timedelta(days=7)}
        )
        mock_todo_repo.get = AsyncMock(return_value=refreshed)

        with (
            patch(_REGISTER, new_callable=AsyncMock, side_effect=_registered),
            time_machine.travel(now, tick=False),
        ):
            response = await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(completed=False), FAKE_USER_ID
            )

        restarted = mock_todo_repo.update.await_args_list[-1].kwargs["update"].expires_at
        assert restarted == now + timedelta(days=7)
        # #2286 review: the response carried the expiry from before the reopen.
        assert response.expires_at == restarted
        assert mock_todo_repo.thread_activity.await_args.args[2:] == (
            TodoActivityEvent.EXPIRY_CHANGED,
            {"because": "reopened", "expires_at": restarted.isoformat()},
        )

    async def test_the_response_to_a_reopen_carries_the_schedule_the_rearm_wrote(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, reopen_seams
    ):
        next_run = datetime(2026, 12, 20, 7, 0, tzinfo=UTC)
        done = _tracked(FAKE_TODO_ID, completed=True)
        mock_todo_repo.find_by_ids = AsyncMock(return_value=[done])
        mock_todo_repo.update = AsyncMock(return_value=_tracked(FAKE_TODO_ID, completed=False))
        armed = _tracked(FAKE_TODO_ID, completed=False).model_copy(
            update={"scheduled_at": next_run}
        )

        async def _stored(todo_id: str, *, user_id: str) -> TodoDocument | None:
            return armed if (todo_id, user_id) == (FAKE_TODO_ID, FAKE_USER_ID) else None

        mock_todo_repo.get = AsyncMock(side_effect=_stored)

        response = await TodoService.update_todo(
            FAKE_TODO_ID, TodoUpdateRequest(completed=False), FAKE_USER_ID
        )

        assert response.scheduled_at == next_run

    async def test_a_bulk_reopen_settles_only_the_tracked_todos_it_reopened(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, reopen_seams
    ):
        done_tracked = _tracked("ca978112ca1bbdcafac231b3", completed=True)
        done_plain = _make_todo_doc(todo_id="3e23e8160039594a33894f65", completed=True)
        open_tracked = _tracked("2e7d2c03a9507ae265ecf5b5", completed=False)
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[done_tracked, done_plain, open_tracked]
        )
        mock_todo_repo.bulk_update = AsyncMock(return_value=3)

        await TodoService.bulk_update_todos(
            BulkUpdateRequest(
                todo_ids=[
                    "ca978112ca1bbdcafac231b3",
                    "3e23e8160039594a33894f65",
                    "2e7d2c03a9507ae265ecf5b5",
                ],
                updates=TodoUpdateRequest(completed=False),
            ),
            FAKE_USER_ID,
        )

        reopen_seams.record.assert_awaited_once_with(
            "ca978112ca1bbdcafac231b3", FAKE_USER_ID, TodoActivityEvent.REOPENED, {"by": "user"}
        )
        reopen_seams.rearm.assert_awaited_once_with(FAKE_USER_ID, ["ca978112ca1bbdcafac231b3"])
        reopen_seams.sync.assert_called_once_with(FAKE_USER_ID)

    async def test_a_reopen_with_no_completed_tracked_todo_touches_no_tracked_state(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, reopen_seams
    ):
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[
                _make_todo_doc(todo_id="3e23e8160039594a33894f65", completed=True),
                _tracked("2e7d2c03a9507ae265ecf5b5", completed=False),
            ]
        )
        mock_todo_repo.bulk_update = AsyncMock(return_value=2)

        await TodoService.bulk_update_todos(
            BulkUpdateRequest(
                todo_ids=["3e23e8160039594a33894f65", "2e7d2c03a9507ae265ecf5b5"],
                updates=TodoUpdateRequest(completed=False),
            ),
            FAKE_USER_ID,
        )

        reopen_seams.record.assert_not_awaited()
        reopen_seams.rearm.assert_not_awaited()
        reopen_seams.sync.assert_not_called()

    async def test_a_reopen_that_does_not_land_leaves_the_todo_as_completed(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync, reopen_seams
    ):
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[_tracked(FAKE_TODO_ID, completed=True)]
        )
        mock_todo_repo.update = AsyncMock(side_effect=RuntimeError("db down"))

        with pytest.raises(RuntimeError):
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(completed=False), FAKE_USER_ID
            )

        reopen_seams.record.assert_not_awaited()
        reopen_seams.rearm.assert_not_awaited()


class TestReopenWatchesTheRefAgain:
    """Completion tore the watches down, so reopening a thread todo must set them back up."""

    async def test_reopening_a_thread_todo_watches_its_thread_both_ways_again(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.find_by_ids = AsyncMock(return_value=[_completed_thread_todo()])
        mock_todo_repo.find_open_by_external_ref = AsyncMock(return_value=None)
        mock_todo_repo.update = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))
        mock_todo_repo.get = AsyncMock(return_value=mock_todo_repo.update.return_value)

        with patch(_REGISTER, new_callable=AsyncMock, side_effect=_registered) as register:
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(completed=False), FAKE_USER_ID
            )

        assert sorted(c.kwargs["trigger_name"] for c in register.await_args_list) == sorted(
            [GMAIL_NEW_MESSAGE_TRIGGER_NAME, GMAIL_EMAIL_SENT_TRIGGER_NAME]
        )
        for c in register.await_args_list:
            assert c.kwargs["todo_id"] == FAKE_TODO_ID
            assert c.kwargs["user_id"] == FAKE_USER_ID
            assert c.kwargs["conditions"] == [_ON_THREAD]
            assert c.kwargs["action"] is SubscriptionAction.EXECUTE
        assert (
            mock_todo_repo.find_by_ids.await_args_list == [call(FAKE_USER_ID, [FAKE_TODO_ID])] * 2
        )
        mock_todo_repo.find_open_by_external_ref.assert_awaited_once_with(FAKE_USER_ID, _THREAD)

    async def test_a_reopen_adds_only_the_watch_the_todo_lost(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        """A bulk completion skips teardown, so its todo can come back still watching."""
        done = _completed_thread_todo(watching=(GMAIL_NEW_MESSAGE_TRIGGER_NAME,))
        mock_todo_repo.find_by_ids = AsyncMock(return_value=[done])
        mock_todo_repo.find_open_by_external_ref = AsyncMock(return_value=None)
        mock_todo_repo.update = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))
        mock_todo_repo.get = AsyncMock(return_value=mock_todo_repo.update.return_value)

        with patch(_REGISTER, new_callable=AsyncMock, side_effect=_registered) as register:
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(completed=False), FAKE_USER_ID
            )

        register.assert_awaited_once()
        assert last_await(register).kwargs["trigger_name"] == GMAIL_EMAIL_SENT_TRIGGER_NAME

    async def test_a_reopen_that_does_not_land_removes_only_the_watch_it_added(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        done = _completed_thread_todo(watching=(GMAIL_NEW_MESSAGE_TRIGGER_NAME,))
        kept_watch = done.trigger_subscriptions[0]
        mock_todo_repo.find_by_ids = AsyncMock(return_value=[done])
        mock_todo_repo.find_open_by_external_ref = AsyncMock(return_value=None)
        mock_todo_repo.update = AsyncMock(side_effect=RuntimeError("db down"))
        created: list[TriggerSubscription] = []

        async def register(
            *, trigger_name: str, conditions: list[SubscriptionCondition], **rest: object
        ) -> tuple[TriggerSubscription, None, bool]:
            subscription, outcome, created_flag = await _registered(
                trigger_name=trigger_name, conditions=conditions, **rest
            )
            created.append(subscription)
            return subscription, outcome, created_flag

        with (
            patch(_REGISTER, new_callable=AsyncMock, side_effect=register),
            patch(_UNREGISTER, new_callable=AsyncMock) as unregister,
            pytest.raises(RuntimeError),
        ):
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(completed=False), FAKE_USER_ID
            )

        (added,) = created
        unregister.assert_awaited_once_with(FAKE_TODO_ID, FAKE_USER_ID, added.id)
        assert added.id != kept_watch.id

    async def test_a_watch_on_another_thread_is_not_this_threads_watch(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        done = _completed_thread_todo()
        done.trigger_subscriptions = [
            TriggerSubscription(
                trigger_name=GMAIL_NEW_MESSAGE_TRIGGER_NAME,
                conditions=[_ON_THREAD.model_copy(update={"value": "other-thread"})],
                action=SubscriptionAction.EXECUTE,
                resolution=SubscriptionResolution.ACCOUNT,
            )
        ]
        mock_todo_repo.find_by_ids = AsyncMock(return_value=[done])
        mock_todo_repo.find_open_by_external_ref = AsyncMock(return_value=None)
        mock_todo_repo.update = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))
        mock_todo_repo.get = AsyncMock(return_value=mock_todo_repo.update.return_value)

        with patch(_REGISTER, new_callable=AsyncMock, side_effect=_registered) as register:
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(completed=False), FAKE_USER_ID
            )

        assert register.await_count == 2

    async def test_a_watch_that_cannot_be_set_leaves_the_todo_completed(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.find_by_ids = AsyncMock(return_value=[_completed_thread_todo()])
        mock_todo_repo.find_open_by_external_ref = AsyncMock(return_value=None)

        with (
            patch(_REGISTER, new_callable=AsyncMock, side_effect=SubscriptionError("down")),
            pytest.raises(SubscriptionError),
        ):
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(completed=False), FAKE_USER_ID
            )

        mock_todo_repo.update.assert_not_awaited()

    async def test_a_reopen_refused_for_a_taken_thread_sets_no_watch(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        holder = _make_todo_doc(title="Reply to Sam")
        mock_todo_repo.find_by_ids = AsyncMock(return_value=[_completed_thread_todo()])
        mock_todo_repo.find_open_by_external_ref = AsyncMock(return_value=holder)

        with (
            patch(_REGISTER, new_callable=AsyncMock, side_effect=_registered) as register,
            pytest.raises(ExternalRefTakenError) as raised,
        ):
            await TodoService.update_todo(
                FAKE_TODO_ID, TodoUpdateRequest(completed=False), FAKE_USER_ID
            )

        assert raised.value.existing is holder
        register.assert_not_awaited()
        mock_todo_repo.update.assert_not_awaited()

    async def test_an_edit_that_does_not_reopen_touches_no_watch(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.find_by_ids = AsyncMock(return_value=[_completed_thread_todo()])
        mock_todo_repo.update = AsyncMock(return_value=_make_todo_doc(todo_id=FAKE_TODO_ID))

        with patch(_REGISTER, new_callable=AsyncMock, side_effect=_registered) as register:
            await TodoService.update_todo(FAKE_TODO_ID, TodoUpdateRequest(title="x"), FAKE_USER_ID)

        register.assert_not_awaited()
        mock_todo_repo.find_by_ids.assert_not_awaited()

    async def test_a_bulk_reopen_watches_each_thread_again(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[_completed_thread_todo("3e23e8160039594a33894f65")]
        )
        mock_todo_repo.find_open_by_external_ref = AsyncMock(return_value=None)
        mock_todo_repo.bulk_update = AsyncMock(return_value=1)

        with patch(_REGISTER, new_callable=AsyncMock, side_effect=_registered) as register:
            await TodoService.bulk_update_todos(
                BulkUpdateRequest(
                    todo_ids=["3e23e8160039594a33894f65"],
                    updates=TodoUpdateRequest(completed=False),
                ),
                FAKE_USER_ID,
            )

        assert {c.kwargs["todo_id"] for c in register.await_args_list} == {
            "3e23e8160039594a33894f65"
        }
        assert register.await_count == 2

    async def test_a_bulk_reopen_of_two_todos_about_one_thread_writes_nothing(
        self, mock_todo_repo, mock_project_repo, mock_vector_utils, mock_sync
    ):
        """Neither is open, so each passes the holder check; the ordered write would half-land."""
        mock_todo_repo.find_by_ids = AsyncMock(
            return_value=[
                _completed_thread_todo("ca978112ca1bbdcafac231b3"),
                _make_todo_doc(todo_id="2e7d2c03a9507ae265ecf5b5", completed=True),
                _completed_thread_todo("3e23e8160039594a33894f65"),
            ]
        )
        mock_todo_repo.find_open_by_external_ref = AsyncMock(return_value=None)

        with (
            patch(_REGISTER, new_callable=AsyncMock, side_effect=_registered) as register,
            pytest.raises(ExternalRefReopenedTwiceError) as raised,
        ):
            await TodoService.bulk_update_todos(
                BulkUpdateRequest(
                    todo_ids=[
                        "ca978112ca1bbdcafac231b3",
                        "2e7d2c03a9507ae265ecf5b5",
                        "3e23e8160039594a33894f65",
                    ],
                    updates=TodoUpdateRequest(completed=False),
                ),
                FAKE_USER_ID,
            )

        assert raised.value.status_code == 409
        assert raised.value.code == "external_ref_reopened_twice"
        assert raised.value.public == {
            "todo_ids": ["ca978112ca1bbdcafac231b3", "3e23e8160039594a33894f65"]
        }
        assert raised.value.message == (
            "Two of the selected todos track the same thing; only one can be reopened"
        )
        mock_todo_repo.bulk_update.assert_not_awaited()
        register.assert_not_awaited()


_REAL = "6ae10080d5575101b9f90861"
# The id gpt-5.6-luna actually sent for _REAL in the ownership eval: the 8th
# hex character copied from a sibling todo created a second later.
_MISCOPIED = "6ae10081d5575101b9f90861"


@pytest.mark.unit
class TestBulkDeleteReportsWhatItDeleted:
    """A bulk delete reports the ids it deleted and the ids that matched nothing, never a guess."""

    async def test_an_id_that_matches_no_todo_is_failed_not_success(self, mock_bulk_repos):
        todo_repo, _ = mock_bulk_repos
        todo_repo.find_by_ids = AsyncMock(return_value=[_make_todo_doc(todo_id=_REAL)])
        todo_repo.bulk_delete = AsyncMock(return_value=1)

        result = await TodoService.bulk_delete_todos([_MISCOPIED, _REAL], FAKE_USER_ID)

        assert result.success == [_REAL]
        assert result.failed == [_MISCOPIED]
