"""Endpoint tests for /api/v1/todos.

Covers the MAX_PAGE_NUMBER page bound on the todo list endpoint, the
happy path with the service faked, and analytics captures on mutations.
"""

from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, time
from unittest.mock import AsyncMock, MagicMock, call, patch
from zoneinfo import ZoneInfo

from httpx import AsyncClient
import pytest

from app.constants.error_codes import BRIEFS_OFF
from app.constants.general import MAX_PAGE_NUMBER
from app.constants.todos import GAIA_TRACKED_LABEL
from app.constants.trigger_gates import GateAuthor
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.todos import todo_repository
from app.models.brief_settings_models import BriefingSchedule
from app.models.todo_models import (
    BulkOperationResponse,
    BulkUpdateRequest,
    PaginationMeta,
    Priority,
    ProjectResponse,
    SearchMode,
    SubTask,
    TodoCounts,
    TodoDayWindow,
    TodoDocument,
    TodoListParams,
    TodoListResponse,
    TodoResponse,
    TodoUpdateRequest,
)
from app.models.trigger_gate_models import AuthoredGate, TriggerGate
from app.models.trigger_subscription_models import (
    SubscriptionAction,
    SubscriptionResolution,
    TriggerSubscription,
)
from app.services.todos.errors import (
    ExternalRefTakenError,
    TodoNotFoundError,
    TrackedTodoWorkflowError,
)
from app.utils.log_identifiers import user_text_shape
from app.utils.timezone import Timezone
from shared.py.analytics import UserId
from shared.py.analytics.catalog.todos import TodosChatOpened, TodosToggled
from shared.py.analytics.catalog.triggers import TriggerGateEdited
from tests.brief_schedule_helpers import NO_BRIEFS, WEEKLY_ONLY, make_schedule
from tests.briefing_helpers import briefs_on
from tests.conftest import FAKE_USER
from tests.helpers import last_await

TODOS_ENDPOINT = "app.api.v1.endpoints.todos"
_TZ_BACKFILL = "app.api.v1.dependencies.oauth_dependencies._backfill_user_timezone"
_IST_HEADER = {"x-timezone": "Asia/Kolkata"}


def _is_ist_midnight(instant: datetime) -> bool:
    return instant.astimezone(ZoneInfo("Asia/Kolkata")).time() == time.min


# 01:00 IST on 2026-11-18.
_IST_WINDOW = TodoDayWindow.for_timezone(
    Timezone.parse("Asia/Kolkata"), datetime(2026, 11, 17, 19, 30, tzinfo=UTC)
)
ANALYTICS_PATCH = "app.api.v1.endpoints.todos.capture"
GATE_SERVICE = "app.services.todos.subscription_gate"

pytestmark = pytest.mark.usefixtures("todo_response_reads")


@pytest.fixture(autouse=True)
def _noop_analytics():
    """Neutralize capture for every test in this module.

    The test app runs a no-op lifespan, so the PostHog provider is never
    registered; a bare capture call would raise KeyError on the
    missing provider. Tests that assert on captures patch the call site again
    and assert on their own mock.
    """
    with patch(ANALYTICS_PATCH):
        yield


def _todo_response() -> TodoResponse:
    return TodoResponse(
        id="d7071d09ca908f903e13d1b4",
        user_id="507f1f77bcf86cd799439011",
        title="Test todo",
        created_at=datetime(2025, 1, 1, tzinfo=UTC),
        updated_at=datetime(2025, 1, 1, tzinfo=UTC),
    )


def _project_response(name: str = "Work") -> ProjectResponse:
    return ProjectResponse(
        id="p1",
        user_id="507f1f77bcf86cd799439011",
        name=name,
        created_at=datetime(2025, 1, 1, tzinfo=UTC),
        updated_at=datetime(2025, 1, 1, tzinfo=UTC),
    )


def _empty_list_response() -> TodoListResponse:
    return TodoListResponse(
        data=[],
        meta=PaginationMeta(total=0, page=1, per_page=50, pages=0, has_next=False, has_prev=False),
    )


class TestListTodos:
    """GET /api/v1/todos."""

    async def test_page_over_max_returns_422(self, client: AsyncClient) -> None:
        resp = await client.get(f"/api/v1/todos?page={MAX_PAGE_NUMBER + 1}")

        assert resp.status_code == 422

    async def test_list_returns_todos(self, client: AsyncClient) -> None:
        with patch(
            f"{TODOS_ENDPOINT}.TodoService.list_todos",
            new_callable=AsyncMock,
            return_value=_empty_list_response(),
        ) as list_todos:
            resp = await client.get("/api/v1/todos?page=1&per_page=50")

        assert resp.status_code == 200
        body = resp.json()
        assert body["data"] == []
        assert body["meta"]["page"] == 1
        assert last_await(list_todos).args[0] == "507f1f77bcf86cd799439011"

    async def test_list_passes_resolved_dates_to_service(self, client: AsyncClient) -> None:
        with patch(
            f"{TODOS_ENDPOINT}.TodoService.list_todos",
            new_callable=AsyncMock,
            return_value=_empty_list_response(),
        ) as list_todos:
            resp = await client.get(
                "/api/v1/todos?page=2&per_page=10"
                "&due_after=2026-01-01T00:00:00Z&due_before=2026-02-01T00:00:00Z"
            )

        assert resp.status_code == 200
        params = last_await(list_todos).args[1]
        assert params.page == 2
        assert params.per_page == 10
        # The explicit range must survive resolution into the search params.
        assert params.due_date_start == datetime(2026, 1, 1, tzinfo=UTC)
        assert params.due_date_end == datetime(2026, 2, 1, tzinfo=UTC)

    async def test_list_buckets_on_the_callers_home_timezone(self, client: AsyncClient) -> None:
        with (
            patch(
                f"{TODOS_ENDPOINT}.TodoService.list_todos",
                new_callable=AsyncMock,
                return_value=_empty_list_response(),
            ) as list_todos,
            patch(_TZ_BACKFILL, new_callable=AsyncMock),
        ):
            resp = await client.get("/api/v1/todos?due_today=true", headers=_IST_HEADER)

        assert resp.status_code == 200
        params = last_await(list_todos).args[1]
        assert params.day_window is not None
        assert _is_ist_midnight(params.day_window.today_start)
        assert params.due_date_start == params.day_window.today_start

    async def test_counts_bucket_on_the_callers_home_timezone(self, client: AsyncClient) -> None:
        with (
            patch(
                "app.services.todos.todo_service.project_repository.get_default_inbox",
                new_callable=AsyncMock,
                return_value=None,
            ) as get_inbox,
            patch(
                "app.services.todos.todo_service.todo_repository.compute_counts",
                new_callable=AsyncMock,
                return_value=TodoCounts(today=2),
            ) as compute_counts,
            patch(_TZ_BACKFILL, new_callable=AsyncMock),
        ):
            resp = await client.get("/api/v1/todos/counts", headers=_IST_HEADER)

        assert resp.status_code == 200
        assert resp.json()["today"] == 2
        get_inbox.assert_awaited_once_with(FAKE_USER.user_id)
        assert last_await(compute_counts).kwargs["user_id"] == FAKE_USER.user_id
        assert _is_ist_midnight(last_await(compute_counts).kwargs["window"].today_start)

    @pytest.mark.regression
    async def test_failed_counts_keep_their_cause_to_the_logs(self, client: AsyncClient) -> None:
        with patch(
            f"{TODOS_ENDPOINT}.user_todo_counts",
            new_callable=AsyncMock,
            side_effect=RuntimeError("db.internal refused"),
        ):
            resp = await client.get("/api/v1/todos/counts")

        assert resp.status_code == 500
        assert resp.json()["message"] == "Failed to retrieve counts"

    async def test_list_logs_the_search_context(self, client: AsyncClient) -> None:
        with (
            patch(
                f"{TODOS_ENDPOINT}.TodoService.list_todos",
                new_callable=AsyncMock,
                return_value=_empty_list_response(),
            ),
            patch(f"{TODOS_ENDPOINT}.log.set") as set_log,
        ):
            resp = await client.get(
                "/api/v1/todos?q=launch&mode=semantic&project_id=p1&page=2&per_page=10"
            )

        assert resp.status_code == 200
        # Every key here is consumed by dashboards/alerts, so a renamed key or a
        # dropped filter set is a silent observability regression.
        set_log.assert_any_call(
            user={"id": "507f1f77bcf86cd799439011"},
            todo={
                "operation": "list",
                "search_mode": "semantic",
                "query": user_text_shape("launch"),
                "page": 2,
                "per_page": 10,
                "filters_applied": ["query", "project"],
                "project_id": "p1",
            },
        )


class TestTodoAnalytics:
    """Analytics captures on todo endpoints without a service-layer capture.

    Single and bulk todo edits are captured inside TodoService (covered by
    test_todo_service.py); these assert the endpoint-only bulk move and subtask
    captures, and that the bulk edits leave theirs to the service.
    """

    async def test_bulk_complete_leaves_the_capture_to_the_service(
        self, client: AsyncClient
    ) -> None:
        with (
            patch(
                f"{TODOS_ENDPOINT}.TodoService.bulk_update_todos",
                new_callable=AsyncMock,
                return_value=BulkOperationResponse(total=2, message="ok"),
            ) as mock_bulk,
            patch(ANALYTICS_PATCH) as mock_capture,
            patch(f"{TODOS_ENDPOINT}.log.set") as set_log,
        ):
            resp = await client.post(
                "/api/v1/todos/bulk/complete",
                json=["d7071d09ca908f903e13d1b4", "todo-2"],
            )

        assert resp.status_code == 200
        set_log.assert_any_call(
            user={"id": "507f1f77bcf86cd799439011"},
            todo={"operation": "bulk_complete", "bulk_count": 2},
        )
        # TodoService.bulk_update_todos captures what it wrote; the endpoint emits nothing.
        mock_capture.assert_not_called()
        mock_bulk.assert_awaited_once_with(
            BulkUpdateRequest(
                todo_ids=["d7071d09ca908f903e13d1b4", "todo-2"],
                updates=TodoUpdateRequest(completed=True),
            ),
            "507f1f77bcf86cd799439011",
        )

    async def test_bulk_update_leaves_the_capture_to_the_service(self, client: AsyncClient) -> None:
        with (
            patch(
                f"{TODOS_ENDPOINT}.TodoService.bulk_update_todos",
                new_callable=AsyncMock,
                return_value=BulkOperationResponse(total=2, message="ok"),
            ) as mock_bulk,
            patch(ANALYTICS_PATCH) as mock_capture,
        ):
            resp = await client.put(
                "/api/v1/todos/bulk",
                json={
                    "todo_ids": ["d7071d09ca908f903e13d1b4", "todo-2"],
                    "updates": {"priority": "high"},
                },
            )

        assert resp.status_code == 200
        assert resp.json() == BulkOperationResponse(total=2, message="ok").model_dump(mode="json")
        mock_bulk.assert_awaited_once_with(
            BulkUpdateRequest(
                todo_ids=["d7071d09ca908f903e13d1b4", "todo-2"],
                updates=TodoUpdateRequest(priority=Priority.HIGH),
            ),
            "507f1f77bcf86cd799439011",
        )
        mock_capture.assert_not_called()

    @pytest.mark.parametrize("action", ["update", "delete", "toggle"])
    async def test_a_subtask_the_todo_does_not_have_is_a_404(
        self, client: AsyncClient, action: str
    ) -> None:
        todo_id = "d7071d09ca908f903e13d1b4"
        other = SubTask(id="sub-1", title="Buy milk", completed=False)
        doc = TodoDocument(
            id=todo_id,
            user_id="507f1f77bcf86cd799439011",
            title="Test todo",
            created_at=datetime(2025, 1, 1, tzinfo=UTC),
            updated_at=datetime(2025, 1, 1, tzinfo=UTC),
            subtasks=[other],
        )
        url = f"/api/v1/todos/{todo_id}/subtasks/gone"
        with (
            patch(f"{TODOS_ENDPOINT}.todo_repository.get", AsyncMock(return_value=doc)),
            patch(
                f"{TODOS_ENDPOINT}.todo_repository.set_subtask_fields", AsyncMock(return_value=doc)
            ),
            patch(f"{TODOS_ENDPOINT}.todo_repository.remove_subtask", AsyncMock(return_value=None)),
        ):
            if action == "update":
                resp = await client.put(url, json={"title": "New"})
            elif action == "delete":
                resp = await client.delete(url)
            else:
                resp = await client.post(f"{url}/toggle")

        assert resp.status_code == 404
        assert resp.json()["message"] == "Subtask not found"

    @pytest.mark.parametrize(
        ("write", "request_line", "body", "named"),
        [
            (
                "add_subtask",
                ("POST", ""),
                {"title": "Buy milk"},
                call("t1", "Buy milk", FAKE_USER.user_id),
            ),
            (
                "edit_subtask",
                ("PUT", "/s1"),
                {"title": "Oat", "completed": True},
                call("t1", "s1", FAKE_USER.user_id, title="Oat", completed=True),
            ),
            ("remove_subtask", ("DELETE", "/s1"), None, call("t1", "s1", FAKE_USER.user_id)),
        ],
    )
    async def test_a_subtask_write_names_whose_it_is_and_a_missing_todo_is_a_404(
        self,
        client: AsyncClient,
        write: str,
        request_line: tuple[str, str],
        body: dict[str, object] | None,
        named: object,
    ) -> None:
        method, path = request_line
        with patch(
            f"{TODOS_ENDPOINT}.{write}", AsyncMock(side_effect=TodoNotFoundError("t1"))
        ) as written:
            resp = await client.request(method, f"/api/v1/todos/t1/subtasks{path}", json=body)

        assert written.await_args_list == [named]
        assert (resp.status_code, resp.json()["message"]) == (404, "Todo t1 not found")

    async def test_toggle_subtask_captures_todo_completed(self, client: AsyncClient) -> None:
        doc = TodoDocument(
            id="d7071d09ca908f903e13d1b4",
            user_id="507f1f77bcf86cd799439011",
            title="Test todo",
            created_at=datetime(2025, 1, 1, tzinfo=UTC),
            updated_at=datetime(2025, 1, 1, tzinfo=UTC),
            subtasks=[SubTask(id="sub-1", title="Buy milk", completed=False)],
        )
        updated_doc = doc.model_copy(deep=True)
        updated_doc.subtasks[0].completed = True
        with (
            patch(
                f"{TODOS_ENDPOINT}.todo_repository.get",
                new_callable=AsyncMock,
                return_value=doc,
            ) as get,
            patch(
                f"{TODOS_ENDPOINT}.todo_repository.set_subtask_fields",
                new_callable=AsyncMock,
                return_value=updated_doc,
            ),
            patch(ANALYTICS_PATCH) as mock_capture,
            patch(f"{TODOS_ENDPOINT}.log.set") as set_log,
        ):
            resp = await client.post("/api/v1/todos/d7071d09ca908f903e13d1b4/subtasks/sub-1/toggle")

        assert resp.status_code == 200
        get.assert_awaited_once_with("d7071d09ca908f903e13d1b4", user_id="507f1f77bcf86cd799439011")
        set_log.assert_any_call(
            user={"id": "507f1f77bcf86cd799439011"},
            todo={"operation": "toggle_subtask", "id": "d7071d09ca908f903e13d1b4"},
        )
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER.user_id),
            TodosToggled(is_subtask=True, completed=True),
        )


class TestTodoWideEventContext:
    """The user and todo namespaces the bulk-move, project and subtask routes stamp.

    These are the only record of who did what on a route whose response body
    carries no operation name, so a renamed key or a dropped namespace is a
    silent observability regression.
    """

    async def test_bulk_move_stamps_the_move(self, client: AsyncClient) -> None:
        with (
            patch(
                f"{TODOS_ENDPOINT}.TodoService.bulk_move_todos",
                new_callable=AsyncMock,
                return_value=BulkOperationResponse(success=["t1"], total=1, message="ok"),
            ),
            patch(f"{TODOS_ENDPOINT}.log.set") as set_log,
        ):
            resp = await client.post(
                "/api/v1/todos/bulk/move",
                json={"todo_ids": ["t1", "t2"], "project_id": "p1"},
            )

        assert resp.status_code == 200
        set_log.assert_any_call(
            user={"id": "507f1f77bcf86cd799439011"},
            todo={"operation": "bulk_move", "bulk_count": 2, "project_id": "p1"},
        )

    async def test_create_project_stamps_the_operation(self, client: AsyncClient) -> None:
        with (
            patch(
                f"{TODOS_ENDPOINT}.ProjectService.create_project",
                new_callable=AsyncMock,
                return_value=_project_response(),
            ),
            patch(f"{TODOS_ENDPOINT}.log.set") as set_log,
        ):
            resp = await client.post("/api/v1/projects", json={"name": "Work"})

        assert resp.status_code == 201
        set_log.assert_any_call(
            user={"id": "507f1f77bcf86cd799439011"},
            todo={"operation": "create_project"},
        )

    async def test_update_project_stamps_the_target(self, client: AsyncClient) -> None:
        with (
            patch(
                f"{TODOS_ENDPOINT}.ProjectService.update_project",
                new_callable=AsyncMock,
                return_value=_project_response(name="Renamed"),
            ),
            patch(f"{TODOS_ENDPOINT}.log.set") as set_log,
        ):
            resp = await client.put("/api/v1/projects/p1", json={"name": "Renamed"})

        assert resp.status_code == 200
        set_log.assert_any_call(
            user={"id": "507f1f77bcf86cd799439011"},
            todo={"operation": "update_project", "project_id": "p1"},
        )

    async def test_delete_project_stamps_the_target(self, client: AsyncClient) -> None:
        with (
            patch(f"{TODOS_ENDPOINT}.ProjectService.delete_project", new_callable=AsyncMock),
            patch(f"{TODOS_ENDPOINT}.log.set") as set_log,
        ):
            resp = await client.delete("/api/v1/projects/p1")

        assert resp.status_code == 204
        set_log.assert_any_call(
            user={"id": "507f1f77bcf86cd799439011"},
            todo={"operation": "delete_project", "project_id": "p1"},
        )

    async def test_a_new_checklist_item_answers_with_the_todos_open_sub_todos(
        self, client: AsyncClient, todo_response_reads: AsyncMock
    ) -> None:
        doc = TodoDocument(
            id="d7071d09ca908f903e13d1b4",
            user_id="507f1f77bcf86cd799439011",
            title="Inbox desk",
            created_at=datetime(2025, 1, 1, tzinfo=UTC),
            updated_at=datetime(2025, 1, 1, tzinfo=UTC),
        )
        todo_response_reads.return_value = {"d7071d09ca908f903e13d1b4": 2}
        with patch(
            f"{TODOS_ENDPOINT}.todo_repository.add_subtask",
            new_callable=AsyncMock,
            return_value=doc,
        ):
            resp = await client.post(
                "/api/v1/todos/d7071d09ca908f903e13d1b4/subtasks", json={"title": "Buy milk"}
            )

        assert resp.json()["sub_todo_count"] == 2
        todo_response_reads.assert_awaited_once_with(
            "507f1f77bcf86cd799439011", ["d7071d09ca908f903e13d1b4"]
        )

    async def test_a_ticked_checklist_item_answers_with_the_todos_open_sub_todos(
        self, client: AsyncClient, todo_response_reads: AsyncMock
    ) -> None:
        doc = TodoDocument(
            id="d7071d09ca908f903e13d1b4",
            user_id="507f1f77bcf86cd799439011",
            title="Inbox desk",
            created_at=datetime(2025, 1, 1, tzinfo=UTC),
            updated_at=datetime(2025, 1, 1, tzinfo=UTC),
            subtasks=[SubTask(id="sub-1", title="Buy milk", completed=False)],
        )
        todo_response_reads.return_value = {"d7071d09ca908f903e13d1b4": 2}
        with (
            patch(
                f"{TODOS_ENDPOINT}.todo_repository.get", new_callable=AsyncMock, return_value=doc
            ),
            patch(
                f"{TODOS_ENDPOINT}.todo_repository.set_subtask_fields",
                new_callable=AsyncMock,
                return_value=doc,
            ),
        ):
            resp = await client.post("/api/v1/todos/d7071d09ca908f903e13d1b4/subtasks/sub-1/toggle")

        assert resp.json()["sub_todo_count"] == 2
        todo_response_reads.assert_awaited_once_with(
            "507f1f77bcf86cd799439011", ["d7071d09ca908f903e13d1b4"]
        )

    async def test_create_subtask_stamps_the_parent_todo(self, client: AsyncClient) -> None:
        doc = TodoDocument(
            id="d7071d09ca908f903e13d1b4",
            user_id="507f1f77bcf86cd799439011",
            title="Test todo",
            created_at=datetime(2025, 1, 1, tzinfo=UTC),
            updated_at=datetime(2025, 1, 1, tzinfo=UTC),
            subtasks=[SubTask(id="sub-1", title="Buy milk", completed=False)],
        )
        with (
            patch(
                f"{TODOS_ENDPOINT}.todo_repository.add_subtask",
                new_callable=AsyncMock,
                return_value=doc,
            ) as add_subtask,
            patch(f"{TODOS_ENDPOINT}.log.set") as set_log,
        ):
            resp = await client.post(
                "/api/v1/todos/d7071d09ca908f903e13d1b4/subtasks", json={"title": "Buy milk"}
            )

        assert resp.status_code == 201
        set_log.assert_any_call(
            user={"id": "507f1f77bcf86cd799439011"},
            todo={"operation": "create_subtask", "id": "d7071d09ca908f903e13d1b4"},
        )
        assert last_await(add_subtask).kwargs["user_id"] == "507f1f77bcf86cd799439011"


class TestListQueryHelpers:
    """The list endpoint's filter labels and due-date resolution, read off TodoListParams."""

    def test_no_filters_applied(self):
        assert TodoListParams().filters_applied == []

    def test_every_filter_applied(self):
        params = TodoListParams(
            q="launch",
            project_id="p1",
            completed=False,
            priority=Priority.HIGH,
            labels=["work"],
            due_today=True,
            due_after=datetime(2026, 1, 1, tzinfo=UTC),
        )

        assert params.filters_applied == [
            "query",
            "project",
            "completed",
            "priority",
            "labels",
            "due_today",
            "date_range",
        ]

    def test_due_this_week_only(self):
        assert TodoListParams(due_this_week=True).filters_applied == ["due_this_week"]

    def test_date_range_from_due_before_only(self):
        params = TodoListParams(due_before=datetime(2026, 1, 1, tzinfo=UTC))

        assert params.filters_applied == ["date_range"]

    def test_due_today_is_the_users_local_day(self):
        search = TodoListParams(due_today=True).to_search_params(_IST_WINDOW)

        assert (search.due_date_start, search.due_date_end) == _IST_WINDOW.today

    def test_due_this_week_starts_after_today(self):
        search = TodoListParams(due_this_week=True).to_search_params(_IST_WINDOW)

        assert (search.due_date_start, search.due_date_end) == _IST_WINDOW.upcoming
        assert search.due_date_start == _IST_WINDOW.tomorrow_start

    def test_the_window_reaches_the_overdue_filter(self):
        search = TodoListParams(overdue=True).to_search_params(_IST_WINDOW)

        assert search.required_day_window == _IST_WINDOW

    def test_explicit_range_passes_through(self):
        after = datetime(2026, 1, 1, tzinfo=UTC)
        before = datetime(2026, 2, 1, tzinfo=UTC)

        search = TodoListParams(due_after=after, due_before=before).to_search_params(_IST_WINDOW)

        assert (search.due_date_start, search.due_date_end) == (after, before)

    def test_no_date_filter_is_none(self):
        search = TodoListParams().to_search_params(_IST_WINDOW)

        assert (search.due_date_start, search.due_date_end) == (None, None)

    def test_search_params_maps_every_field(self):
        after = datetime(2026, 1, 1, tzinfo=UTC)
        before = datetime(2026, 2, 1, tzinfo=UTC)
        params = TodoListParams(
            q="x",
            mode=SearchMode.TEXT,
            project_id="p1",
            completed=True,
            priority=Priority.HIGH,
            has_due_date=True,
            overdue=True,
            labels=["work"],
            page=3,
            per_page=25,
            include_stats=True,
            due_after=after,
            due_before=before,
        ).to_search_params(_IST_WINDOW)

        assert params.q == "x"
        assert params.mode == SearchMode.TEXT
        assert params.project_id == "p1"
        assert params.completed is True
        assert params.priority == Priority.HIGH
        assert params.has_due_date is True
        assert params.overdue is True
        assert params.labels == ["work"]
        assert params.page == 3
        assert params.per_page == 25
        assert params.include_stats is True
        assert params.due_date_start == after
        assert params.due_date_end == before


class TestCreateTodoEndpoint:
    async def test_creating_a_todo_queues_no_workflow_generation(self, client: AsyncClient) -> None:
        """A workflow is generated only when the user presses Generate Workflow on the todo."""
        with (
            patch(
                "app.services.todos.todo_service.TodoService.create_todo",
                new=AsyncMock(return_value=_todo_response()),
            ) as create,
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.queue_todo_workflow_generation",
                new=AsyncMock(return_value=True),
            ) as queue,
        ):
            resp = await client.post("/api/v1/todos", json={"title": "Buy milk"})

        assert resp.status_code == 201
        assert last_await(create).args[0].title == "Buy milk"
        assert last_await(create).args[1] == "507f1f77bcf86cd799439011"
        queue.assert_not_called()


class TestGenerateTodoWorkflow:
    async def test_a_tracked_todo_is_refused_and_nothing_is_queued(
        self, client: AsyncClient
    ) -> None:
        tracked = _todo_response().model_copy(update={"labels": [GAIA_TRACKED_LABEL]})
        queue = AsyncMock(return_value=True)
        with (
            patch(f"{TODOS_ENDPOINT}.TodoService.get_todo", new=AsyncMock(return_value=tracked)),
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.queue_todo_workflow_generation",
                new=queue,
            ),
        ):
            resp = await client.post("/api/v1/todos/d7071d09ca908f903e13d1b4/workflow")

        assert resp.status_code == 409
        queue.assert_not_awaited()

    async def test_the_generate_button_queues_the_todos_workflow(self, client: AsyncClient) -> None:
        queue = AsyncMock(return_value=True)
        with (
            patch(
                f"{TODOS_ENDPOINT}.TodoService.get_todo",
                new=AsyncMock(return_value=_todo_response()),
            ),
            patch(f"{TODOS_ENDPOINT}.delete_cache", new=AsyncMock()),
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.queue_todo_workflow_generation",
                new=queue,
            ),
        ):
            resp = await client.post("/api/v1/todos/d7071d09ca908f903e13d1b4/workflow")

        assert resp.status_code == 200
        queue.assert_awaited_once_with(
            todo_id="d7071d09ca908f903e13d1b4",
            user_id=_todo_response().user_id,
            title="Test todo",
            description="",
        )


class TestBriefDeliveryWithoutADailyBrief:
    """A todo may deliver to the brief only while the user gets a daily brief, as a workflow may."""

    @pytest.mark.parametrize(
        ("briefs", "status"),
        [
            (NO_BRIEFS, 409),
            (WEEKLY_ONLY, 409),
            (make_schedule(), 201),
        ],
    )
    async def test_creating_a_brief_todo(
        self, client: AsyncClient, briefs: BriefingSchedule, status: int
    ) -> None:
        with (
            patch.object(briefing_state_repository, "state_for", new=briefs_on(briefs)),
            patch(
                "app.services.todos.todo_service.TodoService.create_todo",
                new=AsyncMock(return_value=_todo_response()),
            ) as create,
        ):
            resp = await client.post(
                "/api/v1/todos", json={"title": "Watch prices", "delivery": "brief"}
            )

        assert resp.status_code == status
        if status == 409:
            assert resp.json()["code"] == BRIEFS_OFF
            create.assert_not_called()

    async def test_moving_a_todo_onto_the_brief_writes_nothing(self, client: AsyncClient) -> None:
        with (
            patch.object(briefing_state_repository, "state_for", new=briefs_on(NO_BRIEFS)),
            patch.object(todo_repository, "update", new=AsyncMock()) as update,
        ):
            resp = await client.put(
                "/api/v1/todos/d7071d09ca908f903e13d1b4", json={"delivery": "brief"}
            )

        assert resp.status_code == 409
        assert resp.json()["code"] == BRIEFS_OFF
        update.assert_not_called()

    async def test_moving_todos_onto_the_brief_in_bulk_writes_nothing(
        self, client: AsyncClient
    ) -> None:
        with (
            patch.object(briefing_state_repository, "state_for", new=briefs_on(NO_BRIEFS)),
            patch.object(todo_repository, "bulk_update", new=AsyncMock()) as bulk_update,
        ):
            resp = await client.put(
                "/api/v1/todos/bulk",
                json={
                    "todo_ids": ["d7071d09ca908f903e13d1b4", "todo-2"],
                    "updates": {"delivery": "brief"},
                },
            )

        assert resp.status_code == 409
        assert resp.json()["code"] == BRIEFS_OFF
        bulk_update.assert_not_called()


class TestUpdateTodoWorkflowLink:
    async def test_linking_a_workflow_to_a_tracked_todo_is_409(self, client: AsyncClient) -> None:
        with patch(
            f"{TODOS_ENDPOINT}.TodoService.update_todo",
            new=AsyncMock(side_effect=TrackedTodoWorkflowError()),
        ):
            resp = await client.put(
                "/api/v1/todos/d7071d09ca908f903e13d1b4", json={"workflow_id": "wf1"}
            )

        assert resp.status_code == 409
        assert resp.json()["message"] == (
            "Tracked todos run on the agent from their canvas and never link a workflow"
        )


class TestUpdateTodoReschedule:
    async def test_a_tracked_todos_new_time_gets_its_own_job(self, client: AsyncClient) -> None:
        """The run drops a fire its todo's scheduled_at does not name, so the new time needs a job."""
        when = datetime(2026, 10, 1, 4, 30, tzinfo=UTC)
        updated = _todo_response().model_copy(
            update={"vfs_path": "/workspace/gaia-tasks/d7071d09ca908f903e13d1b4"}
        )
        schedule = AsyncMock(return_value=True)
        with (
            patch(f"{TODOS_ENDPOINT}.TodoService.update_todo", new=AsyncMock(return_value=updated)),
            patch(f"{TODOS_ENDPOINT}.schedule_execution", new=schedule),
        ):
            resp = await client.put(
                "/api/v1/todos/d7071d09ca908f903e13d1b4", json={"scheduled_at": when.isoformat()}
            )

        assert resp.status_code == 200
        schedule.assert_awaited_once_with("d7071d09ca908f903e13d1b4", when)


class TestUpdateTodoRecurrence:
    async def test_a_mobile_rrule_round_trips_unchanged(self, client: AsyncClient) -> None:
        """The mobile detail sheet sends an RRULE as display-only recurrence on a plain todo."""
        rrule = "FREQ=MONTHLY;INTERVAL=1;BYMONTHDAY=15"
        stored = _todo_response().model_copy(update={"recurrence": rrule})
        update = AsyncMock(return_value=stored)
        with patch(f"{TODOS_ENDPOINT}.TodoService.update_todo", new=update):
            resp = await client.put(
                "/api/v1/todos/d7071d09ca908f903e13d1b4", json={"recurrence": rrule}
            )

        assert resp.status_code == 200
        assert last_await(update).args[1].recurrence == rrule
        assert resp.json()["recurrence"] == rrule

    async def test_a_refused_tracked_schedule_is_a_422_with_the_reason(
        self, client: AsyncClient
    ) -> None:
        tracked = TodoDocument.model_validate(
            {
                "id": "d7071d09ca908f903e13d1b4",
                "user_id": "u1",
                "title": "Check inbox",
                "labels": [GAIA_TRACKED_LABEL],
            }
        )
        with (
            patch(
                "app.services.todos.todo_service.todo_repository.get",
                new=AsyncMock(return_value=tracked),
            ),
            patch("app.services.todos.todo_service.todo_repository.update", new=AsyncMock()),
        ):
            resp = await client.put(
                "/api/v1/todos/d7071d09ca908f903e13d1b4", json={"recurrence": "* * * * *"}
            )

        assert resp.status_code == 422
        assert "Schedules can repeat at most once an hour." in resp.text


class TestUpdateTodoTimeline:
    """A user's change to a tracked todo's schedule lands on its timeline, attributed to them."""

    async def _put(self, client: AsyncClient, body: dict[str, object], labels: list[str]):
        updated = _todo_response().model_copy(update={"labels": labels})
        recorded = AsyncMock()
        with (
            patch(f"{TODOS_ENDPOINT}.TodoService.update_todo", new=AsyncMock(return_value=updated)),
            patch(f"{TODOS_ENDPOINT}.record_field_changes", new=recorded),
        ):
            resp = await client.put("/api/v1/todos/d7071d09ca908f903e13d1b4", json=body)
        assert resp.status_code == 200
        return recorded

    async def test_turning_a_tracked_todos_delivery_off_is_recorded_as_the_users(
        self, client: AsyncClient
    ) -> None:
        recorded = await self._put(client, {"delivery": "silent"}, [GAIA_TRACKED_LABEL])

        todo_id, user_id, update = recorded.await_args.args
        assert (todo_id, user_id) == ("d7071d09ca908f903e13d1b4", "507f1f77bcf86cd799439011")
        assert update.delivery is WorkflowDelivery.SILENT
        assert recorded.await_args.kwargs == {"by": {"by": "user"}}

    async def test_a_classic_todo_has_no_timeline(self, client: AsyncClient) -> None:
        recorded = await self._put(client, {"priority": "high"}, [])

        recorded.assert_not_awaited()


class TestTodoCanvas:
    async def test_returns_canvas_and_activity(self, client: AsyncClient) -> None:
        doc = TodoDocument(
            id="d7071d09ca908f903e13d1b4",
            user_id="507f1f77bcf86cd799439011",
            title="Fix the thing",
            canvas_content="# Fix the thing",
            activity_content=(
                "- 2026-09-01T09:00:00+00:00 [run_skipped] reason=chat_busy woken_by=schedule\n"
                "- Checked the inbox; nothing new."
            ),
        )
        with (
            patch(
                f"{TODOS_ENDPOINT}.todo_repository.get",
                new_callable=AsyncMock,
                return_value=doc,
            ) as get,
            patch(f"{TODOS_ENDPOINT}.log.set") as set_log,
        ):
            resp = await client.get("/api/v1/todos/d7071d09ca908f903e13d1b4/canvas")

        assert resp.status_code == 200
        set_log.assert_any_call(
            user={"id": "507f1f77bcf86cd799439011"},
            todo={"operation": "get_canvas", "id": "d7071d09ca908f903e13d1b4"},
        )
        assert resp.json() == {
            "content": "# Fix the thing",
            "activity": [
                {
                    "at": "2026-09-01T09:00:00Z",
                    "event": "run_skipped",
                    "facts": {"reason": "chat_busy", "woken_by": "schedule"},
                    "text": None,
                },
                {"at": None, "event": None, "facts": {}, "text": "Checked the inbox; nothing new."},
            ],
        }
        get.assert_awaited_once_with("d7071d09ca908f903e13d1b4", user_id="507f1f77bcf86cd799439011")

    async def test_unset_bodies_read_as_empty(self, client: AsyncClient) -> None:
        doc = TodoDocument(
            id="d7071d09ca908f903e13d1b4", user_id="507f1f77bcf86cd799439011", title="t"
        )
        with patch(
            f"{TODOS_ENDPOINT}.todo_repository.get",
            new_callable=AsyncMock,
            return_value=doc,
        ) as get:
            resp = await client.get("/api/v1/todos/d7071d09ca908f903e13d1b4/canvas")

        assert resp.json() == {"content": "", "activity": []}
        get.assert_awaited_once_with("d7071d09ca908f903e13d1b4", user_id="507f1f77bcf86cd799439011")

    async def test_missing_todo_is_404(self, client: AsyncClient) -> None:
        with patch(
            f"{TODOS_ENDPOINT}.todo_repository.get",
            new_callable=AsyncMock,
            return_value=None,
        ) as get:
            resp = await client.get("/api/v1/todos/d7071d09ca908f903e13d1b4/canvas")

        assert resp.status_code == 404
        assert resp.json()["message"] == "Todo not found"
        get.assert_awaited_once_with("d7071d09ca908f903e13d1b4", user_id="507f1f77bcf86cd799439011")


class TestOpenTodoConversation:
    """The todo's "Open chat": its own chat, reached through the real service."""

    SERVICE = "app.services.todos.todo_conversation"
    OWNER = "507f1f77bcf86cd799439011"
    TODO_ID = "6ab51f1ba7a1fcf0f00ab49a"

    def _todo(self, labels: list[str]) -> TodoDocument:
        return TodoDocument(id=self.TODO_ID, user_id=self.OWNER, title="Watch it", labels=labels)

    async def test_a_tracked_todo_opens_its_own_chat(self, client: AsyncClient) -> None:
        chat = AsyncMock(return_value="conv-todo")
        with (
            patch(
                f"{self.SERVICE}.todo_repository.get",
                new=AsyncMock(return_value=self._todo([GAIA_TRACKED_LABEL])),
            ) as get,
            patch(f"{self.SERVICE}.get_or_create_todo_conversation", new=chat),
            patch(f"{self.SERVICE}.capture") as captured,
            patch(f"{TODOS_ENDPOINT}.log") as log,
        ):
            resp = await client.post(f"/api/v1/todos/{self.TODO_ID}/conversation")

        assert resp.status_code == 200
        assert resp.json() == {"conversation_id": "conv-todo"}
        log.set.assert_called_once_with(
            user={"id": self.OWNER}, todo={"operation": "open_conversation", "id": self.TODO_ID}
        )
        log.set_ns.assert_called_once_with("todo", conversation_id="conv-todo")
        # Only the caller's own todo: another user's id reads as missing.
        get.assert_awaited_once_with(self.TODO_ID, user_id=self.OWNER)
        chat.assert_awaited_once_with(self.OWNER, self.TODO_ID, "Watch it")
        captured.assert_called_once_with(UserId(self.OWNER), TodosChatOpened(todo_id=self.TODO_ID))

    async def test_a_todo_gaia_does_not_track_has_no_chat(self, client: AsyncClient) -> None:
        chat = AsyncMock()
        with (
            patch(
                f"{self.SERVICE}.todo_repository.get",
                new=AsyncMock(return_value=self._todo(["errands"])),
            ),
            patch(f"{self.SERVICE}.get_or_create_todo_conversation", new=chat),
        ):
            resp = await client.post(f"/api/v1/todos/{self.TODO_ID}/conversation")

        assert resp.status_code == 409
        assert (resp.json()["code"], resp.json()["message"]) == (
            "todo_not_tracked",
            "Only a tracked todo has a chat",
        )
        chat.assert_not_awaited()

    async def test_a_todo_that_is_not_the_callers_is_404(self, client: AsyncClient) -> None:
        chat = AsyncMock()
        with (
            patch(f"{self.SERVICE}.todo_repository.get", new=AsyncMock(return_value=None)),
            patch(f"{self.SERVICE}.get_or_create_todo_conversation", new=chat),
        ):
            resp = await client.post(f"/api/v1/todos/{self.TODO_ID}/conversation")

        assert resp.status_code == 404
        assert (resp.json()["code"], resp.json()["message"]) == ("todo_not_found", "Todo not found")
        chat.assert_not_awaited()


class TestReopenOfATakenThread:
    """The 409 body names the open todo, so the client can send the user to it."""

    @staticmethod
    def _taken() -> ExternalRefTakenError:
        holder = TodoDocument(id="f2a013e9f079f7f5ae8e8712", user_id="u1", title="Reply to Sam")
        return ExternalRefTakenError(holder)

    async def test_single_update_is_409_naming_the_open_todo(self, client: AsyncClient) -> None:
        with patch(
            f"{TODOS_ENDPOINT}.TodoService.update_todo",
            new=AsyncMock(side_effect=self._taken()),
        ):
            resp = await client.put(
                "/api/v1/todos/d7071d09ca908f903e13d1b4", json={"completed": False}
            )

        assert resp.status_code == 409
        body = resp.json()
        assert body["code"] == "external_ref_taken"
        assert body["todo_id"] == "f2a013e9f079f7f5ae8e8712"
        assert "Reply to Sam" in body["message"]

    async def test_bulk_update_is_409_naming_the_open_todo(self, client: AsyncClient) -> None:
        with patch(
            f"{TODOS_ENDPOINT}.TodoService.bulk_update_todos",
            new=AsyncMock(side_effect=self._taken()),
        ):
            resp = await client.put(
                "/api/v1/todos/bulk",
                json={"todo_ids": ["a", "b"], "updates": {"completed": False}},
            )

        assert resp.status_code == 409
        assert resp.json()["todo_id"] == "f2a013e9f079f7f5ae8e8712"


class TestEditSubscriptionGate:
    """PATCH /todos/{id}/subscriptions/{id}/gate: the user rewrites or switches one run watch's gate."""

    OWNER = FAKE_USER.user_id
    GAIA_GATE = AuthoredGate(condition="the email is from a customer", author=GateAuthor.GAIA)
    PATH = "/api/v1/todos/d7071d09ca908f903e13d1b4/subscriptions/{subscription_id}/gate"

    @classmethod
    def _todo(cls, *watches: TriggerSubscription, owner: str = OWNER) -> TodoDocument:
        return TodoDocument(
            id="d7071d09ca908f903e13d1b4",
            user_id=owner,
            title="Billing replies",
            created_at=datetime(2025, 1, 1, tzinfo=UTC),
            updated_at=datetime(2025, 1, 1, tzinfo=UTC),
            trigger_subscriptions=list(watches),
        )

    @staticmethod
    def _watch(**overrides: object) -> TriggerSubscription:
        return TriggerSubscription.model_validate(
            {
                "id": "watch-1",
                "trigger_name": "gmail_new_message",
                "action": SubscriptionAction.EXECUTE,
                "resolution": SubscriptionResolution.ACCOUNT,
                **overrides,
            }
        )

    @contextmanager
    def _stored(self, todo: TodoDocument) -> Generator[tuple[AsyncMock, MagicMock]]:
        """Serve todo to its owner only, and store a gate write on it."""

        async def get(todo_id: str, *, user_id: str) -> TodoDocument | None:
            return todo if (todo_id, user_id) == (todo.id, todo.user_id) else None

        async def set_gate(
            todo_id: str, *, user_id: str, subscription_id: str, gate: TriggerGate
        ) -> TodoDocument:
            watches = [
                w.model_copy(update={"gate": gate}) if w.id == subscription_id else w
                for w in todo.trigger_subscriptions
            ]
            return todo.model_copy(update={"trigger_subscriptions": watches})

        with (
            patch(f"{GATE_SERVICE}.todo_repository.get", new=AsyncMock(side_effect=get)),
            patch(
                f"{GATE_SERVICE}.todo_repository.set_subscription_gate",
                new=AsyncMock(side_effect=set_gate),
            ) as write,
            patch("app.services.triggers.gate_edits.capture") as capture,
        ):
            yield write, capture

    async def test_a_rewritten_condition_is_stored_as_the_users(self, client: AsyncClient) -> None:
        with self._stored(self._todo(self._watch(gate=self.GAIA_GATE))) as (write, capture):
            resp = await client.patch(
                self.PATH.format(subscription_id="watch-1"),
                json={"condition": "the email is about an invoice", "author": "gaia"},
            )

        assert resp.status_code == 200
        stored = AuthoredGate(condition="the email is about an invoice", author=GateAuthor.USER)
        assert last_await(write).args == ("d7071d09ca908f903e13d1b4",)
        assert last_await(write).kwargs == {
            "user_id": self.OWNER,
            "subscription_id": "watch-1",
            "gate": stored,
        }
        gate = resp.json()["trigger_subscriptions"][0]["gate"]
        assert (gate["display_condition"], gate["author"], gate["enabled"]) == (
            "the email is about an invoice",
            "user",
            True,
        )
        capture.assert_called_once_with(
            UserId(self.OWNER),
            TriggerGateEdited(owner_type="todo", action="edited", gate_kind="authored"),
        )

    async def test_the_wide_event_and_the_audit_trail_name_the_edit(
        self, client: AsyncClient
    ) -> None:
        with (
            self._stored(self._todo(self._watch(gate=self.GAIA_GATE))),
            patch(f"{TODOS_ENDPOINT}.log") as log,
        ):
            resp = await client.patch(
                self.PATH.format(subscription_id="watch-1"),
                json={"condition": "the email is about an invoice", "enabled": False},
            )

        assert resp.status_code == 200
        log.set.assert_called_once_with(
            user={"id": self.OWNER},
            todo={
                "operation": "edit_subscription_gate",
                "id": "d7071d09ca908f903e13d1b4",
                "subscription_id": "watch-1",
                "gate_condition_sent": True,
                "gate_enabled": False,
            },
        )
        log.audit.assert_called_once_with(
            "todo watch gate edited",
            actor=self.OWNER,
            resource="watch-1",
            todo_id="d7071d09ca908f903e13d1b4",
            enabled=False,
        )
        log.set_ns.assert_called_once_with("todo", outcome="success")

    async def test_turning_it_off_keeps_the_condition(self, client: AsyncClient) -> None:
        with self._stored(self._todo(self._watch(gate=self.GAIA_GATE))) as (write, _):
            resp = await client.patch(
                self.PATH.format(subscription_id="watch-1"), json={"enabled": False}
            )

        assert resp.status_code == 200
        assert last_await(write).kwargs["gate"] == self.GAIA_GATE.model_copy(
            update={"enabled": False}
        )
        gate = resp.json()["trigger_subscriptions"][0]["gate"]
        assert (gate["display_condition"], gate["enabled"]) == (self.GAIA_GATE.condition, False)

    @pytest.mark.parametrize(
        "action",
        [SubscriptionAction.NOTIFY, SubscriptionAction.COMPLETE, SubscriptionAction.UNBLOCK],
    )
    async def test_a_watch_that_starts_no_run_takes_no_gate(
        self, client: AsyncClient, action: SubscriptionAction
    ) -> None:
        with self._stored(self._todo(self._watch(action=action))) as (write, capture):
            resp = await client.patch(
                self.PATH.format(subscription_id="watch-1"),
                json={"condition": "the email is about an invoice"},
            )

        assert resp.status_code == 422
        write.assert_not_awaited()
        capture.assert_not_called()

    async def test_another_users_todo_is_not_found(self, client: AsyncClient) -> None:
        theirs = self._todo(self._watch(gate=self.GAIA_GATE), owner="507f1f77bcf86cd799439099")
        with self._stored(theirs) as (write, _):
            resp = await client.patch(
                self.PATH.format(subscription_id="watch-1"), json={"enabled": False}
            )

        assert resp.status_code == 404
        write.assert_not_awaited()

    async def test_an_unknown_watch_is_not_found(self, client: AsyncClient) -> None:
        with self._stored(self._todo(self._watch(gate=self.GAIA_GATE))) as (write, _):
            resp = await client.patch(
                self.PATH.format(subscription_id="watch-2"), json={"enabled": False}
            )

        assert resp.status_code == 404
        write.assert_not_awaited()
