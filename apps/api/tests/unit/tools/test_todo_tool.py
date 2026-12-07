"""Unit tests for app.agents.tools.todo_tool."""

from datetime import UTC, datetime, timedelta
import inspect
from typing import Any, ClassVar, NamedTuple, cast
from unittest.mock import ANY, AsyncMock, MagicMock, patch

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import ValidationError
import pytest

from app.agents.tools import todo_tool as todo_tool_module
from app.agents.tools.todo_tool import (
    add_checklist_item,
    delete_checklist_item,
    update_checklist_item,
)
from app.constants.log_tags import LogTag
from app.constants.todos import TODO_STATS_LABEL_LIMIT
from app.models.agent_models import RunUserMissingError
from app.models.todo_models import (
    BulkOperationResponse,
    PaginationMeta,
    Priority,
    ProjectResponse,
    SearchMode,
    SubTask,
    TodoCounts,
    TodoDayWindow,
    TodoLabelCount,
    TodoListResponse,
    TodoResponse,
    TodoSearchParams,
    TodoStats,
    TodoUpdateRequest,
)
from app.services.todos.errors import TodoNotFoundError
from app.services.todos.todo_bulk_service import BulkCompletion
from app.utils.timezone import Timezone
from tests.helpers import captured_wide_event
from tests.tool_helpers import tool_coroutine

# Module-level patch: check_and_increment must return a plain dict, not an AsyncMock, so
# @with_rate_limiting doesn't crash iterating usage_info.items().
_rl_patch = patch(
    "app.decorators.rate_limiting.tiered_limiter.check_and_increment",
    new_callable=AsyncMock,
    return_value={},
)
_rl_patch.start()

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

FAKE_USER_ID = "507f1f77bcf86cd799439011"

MODULE = "app.agents.tools.todo_tool"


class _UTCOnlyDateTime(datetime):
    """datetime stand-in whose now(None) (local time) reads a different date than now(UTC).

    The todo tools read the UTC clock and place it on the user's home timezone; this clock makes
    a host-local read produce a wrong window the exact-boundary assertions can see.
    """

    @classmethod
    def now(cls, tz: datetime | None = None) -> datetime:  # type: ignore[override]  # mirrors datetime.now's optional-tz signature deliberately
        if tz is None:
            return cls(2026, 6, 14, 20, 0)  # naive local read: previous day
        return cls(2026, 6, 15, 2, 0, tzinfo=UTC)


RUN_ACTOR = "GAIA in conversation conv-123"


def _make_config(user_id: str = FAKE_USER_ID) -> dict[str, Any]:
    return {
        "configurable": {
            "user_id": user_id,
            "user_timezone": "Asia/Kolkata",
            "conversation_id": "conv-1234567890",
        },
        "metadata": {"user_id": user_id},
    }


# The fake clock's 2026-06-15 02:00 UTC is 07:30 IST, so the user's today starts 18:30 UTC the day before.
_IST_TODAY_START = datetime(2026, 6, 14, 18, 30, tzinfo=UTC)


def _make_todo_response(**overrides: Any) -> TodoResponse:
    """Create a TodoResponse."""
    defaults = {
        "id": "todo-1",
        "user_id": FAKE_USER_ID,
        "title": "Test Todo",
        "description": "A test todo",
        "labels": ["test"],
        "due_date": None,
        "due_date_timezone": None,
        "priority": Priority.NONE,
        "project_id": None,
        "completed": False,
        "completed_at": None,
        "subtasks": [],
        "workflow_id": None,
        "workflow_categories": [],
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    }
    defaults.update(overrides)
    return TodoResponse.model_validate(defaults)


def _make_project_response(**overrides: Any) -> ProjectResponse:
    """Create a ProjectResponse."""
    defaults = {
        "id": "proj-1",
        "user_id": FAKE_USER_ID,
        "name": "My Project",
        "description": "A project",
        "color": "#FF5733",
        "created_at": datetime.now(UTC).isoformat(),
        "updated_at": datetime.now(UTC).isoformat(),
    }
    defaults.update(overrides)
    return ProjectResponse.model_validate(defaults)


def _card(**fields: object) -> dict[str, object]:
    """Return the todo_data card the tool streams: every field it does not set arrives as null."""
    unset = ("todos", "projects", "project_completion", "stats", "counts", "summary")
    return {**dict.fromkeys(unset), **fields}


def _writer_mock() -> MagicMock:
    return MagicMock()


_IST_WINDOW = TodoDayWindow.for_timezone(
    Timezone.parse("Asia/Kolkata"), datetime(2026, 6, 15, 2, 0, tzinfo=UTC)
)


def _summary_todo(title: str) -> TodoResponse:
    return TodoResponse(
        id=f"id-{title}",
        user_id=FAKE_USER_ID,
        title=title,
        created_at=datetime(2026, 6, 1, tzinfo=UTC),
        updated_at=datetime(2026, 6, 1, tzinfo=UTC),
    )


class _SummaryPages:
    """Serves each summary bucket's page, refusing any search the summary should not make."""

    # bucket -> (total over every todo, titles on the preview page)
    PAGES: ClassVar[dict[str, tuple[int, list[str]]]] = {
        "today": (7, ["t1"]),
        "overdue": (1, ["o1"]),
        "upcoming": (0, []),
        "high": (2, ["h1", "h2"]),
        "completed": (3, ["c1"]),
    }

    def __init__(self) -> None:
        self.served: list[str] = []

    def _which(self, params: TodoSearchParams) -> str:
        open_preview = TodoSearchParams(
            mode=SearchMode.TEXT, per_page=5, completed=False, day_window=_IST_WINDOW
        )
        searches = {
            "today": open_preview.model_copy(
                update={
                    "due_date_start": _IST_WINDOW.today.start,
                    "due_date_end": _IST_WINDOW.today.end,
                }
            ),
            "overdue": open_preview.model_copy(update={"overdue": True}),
            "upcoming": open_preview.model_copy(
                update={
                    "due_date_start": _IST_WINDOW.upcoming.start,
                    "due_date_end": _IST_WINDOW.upcoming.end,
                }
            ),
            "high": open_preview.model_copy(update={"priority": Priority.HIGH}),
            "completed": open_preview.model_copy(
                update={"completed": True, "completed_after": _IST_WINDOW.today_start}
            ),
        }
        for name, search in searches.items():
            if params.model_dump() == search.model_dump():
                return name
        raise AssertionError(f"unexpected summary search: {params!r}")

    def dumped(self, name: str) -> list[dict[str, Any]]:
        return [_summary_todo(t).model_dump(mode="json") for t in self.PAGES[name][1]]

    def bucket(self, name: str, *, has_more: bool) -> dict[str, Any]:
        return {"count": self.PAGES[name][0], "todos": self.dumped(name), "has_more": has_more}

    async def serve(self, user_id: str, params: TodoSearchParams) -> TodoListResponse:
        assert user_id == FAKE_USER_ID
        name = self._which(params)
        self.served.append(name)
        total, titles = self.PAGES[name]
        return TodoListResponse(
            data=[_summary_todo(t) for t in titles],
            meta=PaginationMeta(
                total=total, page=1, per_page=5, pages=1, has_next=False, has_prev=False
            ),
        )


# ---------------------------------------------------------------------------
# Tests: create_todo
# ---------------------------------------------------------------------------


class TestCreateTodo:
    """Tests for the create_todo tool."""

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.TodoService.create_todo", new_callable=AsyncMock)
    async def test_happy_path(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        todo = _make_todo_response(title="Buy groceries")
        mock_service.return_value = todo

        from app.agents.tools.todo_tool import create_todo

        result = await create_todo.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            title="Buy groceries",
        )

        assert result["error"] is None
        assert result["todo"]["title"] == "Buy groceries"
        mock_service.assert_awaited_once()
        created, owner = mock_service.await_args.args
        assert created.title == "Buy groceries"
        assert owner == FAKE_USER_ID

    @pytest.mark.parametrize("execution_mode", ["interactive", "background"])
    async def test_creating_a_todo_never_generates_a_workflow(self, execution_mode: str) -> None:
        """Workflows are generated only on the todo's Generate Workflow button, never on create."""
        config = _make_config()
        config["configurable"]["execution_mode"] = execution_mode
        queue = AsyncMock(return_value=True)
        with (
            patch(f"{MODULE}.current_stream_writer", return_value=_writer_mock()),
            patch(
                "app.services.todos.todo_service.TodoService.create_todo",
                new_callable=AsyncMock,
                return_value=_make_todo_response(title="Call the bank"),
            ),
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.queue_todo_workflow_generation",
                queue,
            ),
        ):
            from app.agents.tools.todo_tool import create_todo

            result = await create_todo.coroutine(config=config, title="Call the bank")  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime

        assert result["todo"]["title"] == "Call the bank"
        queue.assert_not_called()

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.TodoService.create_todo", new_callable=AsyncMock)
    async def test_service_failure_returns_error(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_service.side_effect = Exception("DB connection failed")

        from app.agents.tools.todo_tool import create_todo

        result = await create_todo.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            title="Buy groceries",
        )

        assert "Error creating todo" in result["error"]
        assert result["todo"] is None

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.TodoService.create_todo", new_callable=AsyncMock)
    async def test_with_all_optional_params(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        todo = _make_todo_response(
            title="Detailed task",
            priority=Priority.HIGH,
            labels=["work", "urgent"],
            project_id="proj-1",
        )
        mock_service.return_value = todo

        from app.agents.tools.todo_tool import create_todo

        result = await create_todo.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            title="Detailed task",
            description="A detailed description",
            labels=["work", "urgent"],
            priority="high",
            project_id="proj-1",
        )

        assert result["error"] is None
        assert result["todo"]["priority"] == Priority.HIGH


# ---------------------------------------------------------------------------
# Tests: list_todos
# ---------------------------------------------------------------------------


class TestListTodos:
    """Tests for the list_todos tool."""

    @patch(f"{MODULE}.datetime", _UTCOnlyDateTime)
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.get_all_todos_service", new_callable=AsyncMock)
    async def test_overdue_is_judged_on_the_users_day(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        mock_service.return_value = []

        from app.agents.tools.todo_tool import list_todos

        await list_todos.coroutine(config=_make_config(), overdue=True)  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime

        assert mock_service.await_args.kwargs["overdue"] is True
        assert mock_service.await_args.kwargs["day_window"] == _IST_WINDOW

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.get_all_todos_service", new_callable=AsyncMock)
    async def test_happy_path(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        todos = [_make_todo_response(title=f"Todo {i}") for i in range(3)]
        mock_service.return_value = todos

        from app.agents.tools.todo_tool import list_todos

        result = await list_todos.coroutine(config=_make_config())  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime

        assert result["error"] is None
        assert result["count"] == 3
        assert len(result["todos"]) == 3

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.get_all_todos_service", new_callable=AsyncMock)
    async def test_limit_capped_at_100(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        mock_service.return_value = []

        from app.agents.tools.todo_tool import list_todos

        await list_todos.coroutine(config=_make_config(), limit=200)  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime

        # Service should be called with limit=100 (capped)
        call_kwargs = mock_service.call_args
        assert call_kwargs.kwargs["limit"] == 100

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.get_all_todos_service", new_callable=AsyncMock)
    async def test_service_failure(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_service.side_effect = Exception("timeout")

        from app.agents.tools.todo_tool import list_todos

        result = await list_todos.coroutine(config=_make_config())  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime

        assert "Error listing todos" in result["error"]
        assert result["todos"] == []

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.get_all_todos_service", new_callable=AsyncMock)
    async def test_empty_results(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        mock_service.return_value = []

        from app.agents.tools.todo_tool import list_todos

        result = await list_todos.coroutine(config=_make_config())  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime

        assert result["error"] is None
        assert result["count"] == 0
        assert result["todos"] == []


# ---------------------------------------------------------------------------
# Tests: update_todo
# ---------------------------------------------------------------------------


class TestUpdateTodo:
    """Tests for the update_todo tool."""

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.TodoService.update_todo", new_callable=AsyncMock)
    async def test_happy_path(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        updated = _make_todo_response(title="Updated Title")
        mock_service.return_value = updated

        from app.agents.tools.todo_tool import update_todo

        result = await update_todo.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            todo_id="todo-1",
            title="Updated Title",
        )

        assert result["error"] is None
        assert result["todo"]["title"] == "Updated Title"

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.TodoService.update_todo", new_callable=AsyncMock)
    async def test_a_tracked_todos_timeline_names_the_run_that_changed_it(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        mock_service.return_value = _make_todo_response()

        from app.agents.tools.todo_tool import update_todo

        await update_todo.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(), todo_id="todo-1", title="Updated Title"
        )

        mock_service.assert_awaited_once_with(
            "todo-1", TodoUpdateRequest(title="Updated Title"), FAKE_USER_ID, by=RUN_ACTOR
        )

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.TodoService.update_todo", new_callable=AsyncMock)
    async def test_mark_complete(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        updated = _make_todo_response(completed=True)
        mock_service.return_value = updated

        from app.agents.tools.todo_tool import update_todo

        result = await update_todo.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            todo_id="todo-1",
            completed=True,
        )

        assert result["error"] is None
        assert result["todo"]["completed"] is True

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.TodoService.update_todo", new_callable=AsyncMock)
    async def test_service_failure(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_service.side_effect = Exception("Not found")

        from app.agents.tools.todo_tool import update_todo

        result = await update_todo.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            todo_id="todo-1",
            title="New Title",
        )

        assert "Error updating todo" in result["error"]
        assert result["todo"] is None


# ---------------------------------------------------------------------------
# Tests: delete_todo
# ---------------------------------------------------------------------------


class TestDeleteTodo:
    """Tests for the delete_todo tool."""

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.delete_todo_service", new_callable=AsyncMock)
    @patch(f"{MODULE}.get_todo_service", new_callable=AsyncMock)
    async def test_happy_path(
        self,
        mock_get_todo: AsyncMock,
        mock_delete: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        mock_get_todo.return_value = _make_todo_response(title="To Delete")

        from app.agents.tools.todo_tool import delete_todo

        result = await delete_todo.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            todo_id="todo-1",
        )

        assert result["success"] is True
        assert result["error"] is None
        mock_delete.assert_awaited_once()

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.get_todo_service", new_callable=AsyncMock)
    async def test_todo_not_found_raises_error(
        self,
        mock_get_todo: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_get_todo.side_effect = Exception("Todo not found")

        from app.agents.tools.todo_tool import delete_todo

        result = await delete_todo.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            todo_id="nonexistent",
        )

        assert "Error deleting todo" in result["error"]
        assert result["success"] is False


# ---------------------------------------------------------------------------
# Tests: search_todos
# ---------------------------------------------------------------------------


class TestSearchTodos:
    """Tests for the search_todos tool."""

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.search_todos_service", new_callable=AsyncMock)
    async def test_one_call_searches_every_query(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        by_query = {
            "rent": [_make_todo_response(title="Pay rent")],
            "passport": [_make_todo_response(id="todo-2", title="Renew passport")],
            "gym": [],
        }
        mock_service.side_effect = lambda query, user_id: by_query[query]

        from app.agents.tools.todo_tool import SearchTodosResult, search_todos

        result = await tool_coroutine(search_todos, SearchTodosResult)(
            config=_make_config(),
            queries=["rent", "passport", "gym"],
        )

        assert result["error"] is None
        assert [group["query"] for group in result["results"]] == ["rent", "passport", "gym"]
        assert [group["count"] for group in result["results"]] == [1, 1, 0]
        assert result["results"][1]["todos"][0]["title"] == "Renew passport"
        assert result["count"] == 2
        assert [c.args for c in mock_service.await_args_list] == [
            ("rent", FAKE_USER_ID),
            ("passport", FAKE_USER_ID),
            ("gym", FAKE_USER_ID),
        ]
        card = mock_writer_factory.return_value.call_args.args[0]["todo_data"]
        assert card["message"] == "Found 2 tasks across 3 searches"

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.search_todos_service", new_callable=AsyncMock)
    async def test_no_results(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        mock_service.return_value = []

        from app.agents.tools.todo_tool import SearchTodosResult, search_todos

        result = await tool_coroutine(search_todos, SearchTodosResult)(
            config=_make_config(),
            queries=["nonexistent"],
        )

        assert result == {
            "results": [{"query": "nonexistent", "count": 0, "todos": []}],
            "count": 0,
            "error": None,
        }
        card = mock_writer_factory.return_value.call_args.args[0]["todo_data"]
        assert card["message"] == "Found 0 tasks across 1 search"

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.search_todos_service", new_callable=AsyncMock)
    async def test_a_failed_search_returns_its_error_and_no_results(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        mock_service.side_effect = Exception("DB down")

        from app.agents.tools.todo_tool import SearchTodosResult, search_todos

        result = await tool_coroutine(search_todos, SearchTodosResult)(
            config=_make_config(),
            queries=["rent"],
        )

        assert result == {"error": "Error searching todos: DB down", "results": []}

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.search_todos_service", new_callable=AsyncMock)
    async def test_card_streams_each_todo_once(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        writer = _writer_mock()
        mock_writer_factory.return_value = writer
        shared = _make_todo_response(title="Pay rent flat")
        mock_service.return_value = [shared]

        from app.agents.tools.todo_tool import SearchTodosResult, search_todos

        await tool_coroutine(search_todos, SearchTodosResult)(
            config=_make_config(),
            queries=["rent", "flat"],
        )

        card = writer.call_args.args[0]
        assert len(card["todo_data"]["todos"]) == 1


# ---------------------------------------------------------------------------
# Tests: semantic_search_todos
# ---------------------------------------------------------------------------


class TestSemanticSearchTodos:
    """Tests for the semantic_search_todos tool."""

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.semantic_search_todos_service", new_callable=AsyncMock)
    async def test_happy_path(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        mock_service.return_value = [_make_todo_response()]

        from app.agents.tools.todo_tool import semantic_search_todos

        result = await semantic_search_todos.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            query="tasks related to shopping",
        )

        assert result["error"] is None
        assert result["search_type"] == "semantic"
        assert result["count"] == 1

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.semantic_search_todos_service", new_callable=AsyncMock)
    async def test_limit_capped_at_50(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        mock_service.return_value = []

        from app.agents.tools.todo_tool import semantic_search_todos

        await semantic_search_todos.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            query="anything",
            limit=100,
        )

        call_kwargs = mock_service.call_args.kwargs
        assert call_kwargs["limit"] == 50


# ---------------------------------------------------------------------------
# Tests: get_todo_statistics
# ---------------------------------------------------------------------------


class TestGetTodoStatistics:
    """Tests for the get_todo_statistics tool."""

    @patch(f"{MODULE}.datetime", _UTCOnlyDateTime)
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.user_todo_counts", new_callable=AsyncMock)
    @patch(f"{MODULE}.todo_repository.compute_stats", new_callable=AsyncMock)
    async def test_happy_path(
        self,
        mock_service: AsyncMock,
        mock_counts: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        writer = _writer_mock()
        mock_writer_factory.return_value = writer
        mock_service.return_value = TodoStats(total=10, completed=5, pending=5)
        mock_counts.return_value = TodoCounts(inbox=1, today=2, upcoming=3, completed=5, overdue=4)

        from app.agents.tools.todo_tool import get_todo_statistics

        result = await get_todo_statistics.coroutine(config=_make_config())  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime

        assert result["error"] is None
        assert result["stats"]["total"] == 10
        mock_service.assert_awaited_once_with(user_id=FAKE_USER_ID, window=_IST_WINDOW)
        mock_counts.assert_awaited_once_with(FAKE_USER_ID, _IST_WINDOW)
        card = writer.call_args.args[0]["todo_data"]
        assert (card["action"], card["message"]) == ("stats", "Here's your task overview")
        assert card["stats"]["total"] == 10
        assert card["counts"] == {
            "inbox": 1,
            "today": 2,
            "upcoming": 3,
            "completed": 5,
            "overdue": 4,
        }


# ---------------------------------------------------------------------------
# Tests: get_today_todos
# ---------------------------------------------------------------------------


class TestGetTodayTodos:
    """Tests for the get_today_todos tool."""

    @patch(f"{MODULE}.datetime", _UTCOnlyDateTime)
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.get_todos_by_date_range", new_callable=AsyncMock)
    async def test_happy_path(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        mock_service.return_value = [_make_todo_response()]

        from app.agents.tools.todo_tool import get_today_todos

        result = await get_today_todos.coroutine(config=_make_config())  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime

        assert result["error"] is None
        assert result["count"] == 1
        (user_arg, start, end), _ = mock_service.await_args
        assert user_arg == FAKE_USER_ID
        assert start == _IST_TODAY_START
        assert end == _IST_TODAY_START + timedelta(days=1, microseconds=-1)

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.get_todos_by_date_range", new_callable=AsyncMock)
    async def test_service_error(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_service.side_effect = Exception("DB error")

        from app.agents.tools.todo_tool import get_today_todos

        result = await get_today_todos.coroutine(config=_make_config())  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime

        assert "Error getting today's todos" in result["error"]
        assert result["todos"] == []


# ---------------------------------------------------------------------------
# Tests: get_upcoming_todos
# ---------------------------------------------------------------------------


class TestGetUpcomingTodos:
    """Tests for the get_upcoming_todos tool."""

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.get_todos_by_date_range", new_callable=AsyncMock)
    async def test_happy_path_default_days(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        mock_service.return_value = [_make_todo_response(), _make_todo_response()]

        from app.agents.tools.todo_tool import get_upcoming_todos

        result = await get_upcoming_todos.coroutine(config=_make_config())  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime

        assert result["error"] is None
        assert result["count"] == 2

    @patch(f"{MODULE}.datetime", _UTCOnlyDateTime)
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.get_todos_by_date_range", new_callable=AsyncMock)
    async def test_custom_days(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        mock_service.return_value = []

        from app.agents.tools.todo_tool import get_upcoming_todos

        result = await get_upcoming_todos.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            days=14,
        )

        assert result["error"] is None
        assert result["count"] == 0
        (user_arg, start, end), _ = mock_service.await_args
        assert user_arg == FAKE_USER_ID
        tomorrow_start = _IST_TODAY_START + timedelta(days=1)
        assert start == tomorrow_start
        assert end == tomorrow_start + timedelta(days=14, microseconds=-1)


# ---------------------------------------------------------------------------
# Tests: create_project
# ---------------------------------------------------------------------------


class TestCreateProject:
    """Tests for the create_project tool."""

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.create_project_service", new_callable=AsyncMock)
    async def test_happy_path(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        project = _make_project_response(name="New Project")
        mock_service.return_value = project

        from app.agents.tools.todo_tool import create_project

        result = await create_project.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            name="New Project",
        )

        assert result["error"] is None
        assert result["project"]["name"] == "New Project"


# ---------------------------------------------------------------------------
# Tests: list_projects
# ---------------------------------------------------------------------------


class TestListProjects:
    """Tests for the list_projects tool."""

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.todo_repository.compute_stats", new_callable=AsyncMock)
    @patch(f"{MODULE}.get_all_projects_service", new_callable=AsyncMock)
    async def test_happy_path(
        self,
        mock_service: AsyncMock,
        mock_stats: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        writer = _writer_mock()
        mock_writer_factory.return_value = writer
        mock_service.return_value = [_make_project_response()]
        mock_stats.return_value = TodoStats(
            by_project={"proj-1": 4, "proj-2": 3}, pending_by_project={"proj-1": 1, "proj-2": 3}
        )

        from app.agents.tools.todo_tool import list_projects

        result = await list_projects.coroutine(config=_make_config())  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime

        assert result["error"] is None
        assert result["count"] == 1
        card = writer.call_args.args[0]["todo_data"]
        assert card["projects"][0]["id"] == "proj-1"
        assert card["project_completion"] == {"proj-1": 75, "proj-2": 0}


# ---------------------------------------------------------------------------
# Tests: delete_project
# ---------------------------------------------------------------------------


class TestUpdateProject:
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.update_project_service", new_callable=AsyncMock)
    async def test_the_run_users_project_is_updated(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        mock_service.return_value = _make_project_response(name="Renamed")

        from app.agents.tools.todo_tool import update_project

        result = await update_project.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(), project_id="proj-1", name="Renamed"
        )

        assert result["error"] is None
        assert result["project"]["name"] == "Renamed"
        project_id, request, user_id = mock_service.await_args.args
        assert (project_id, request.name, user_id) == ("proj-1", "Renamed", FAKE_USER_ID)


# ---------------------------------------------------------------------------
# Tests: delete_project
# ---------------------------------------------------------------------------


class TestDeleteProject:
    """Tests for the delete_project tool."""

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.delete_project_service", new_callable=AsyncMock)
    @patch(f"{MODULE}.get_all_projects_service", new_callable=AsyncMock)
    async def test_happy_path(
        self,
        mock_get_all: AsyncMock,
        mock_delete: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        project = _make_project_response(id="proj-1", name="To Delete")
        mock_get_all.return_value = [project]

        from app.agents.tools.todo_tool import delete_project

        result = await delete_project.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            project_id="proj-1",
        )

        assert result["success"] is True
        assert result["error"] is None

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.delete_project_service", new_callable=AsyncMock)
    @patch(f"{MODULE}.get_all_projects_service", new_callable=AsyncMock)
    async def test_project_not_found_uses_unknown(
        self,
        mock_get_all: AsyncMock,
        mock_delete: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        """When the project is not in the list, the name defaults to 'Unknown Project'."""
        writer = _writer_mock()
        mock_writer_factory.return_value = writer
        mock_get_all.return_value = []

        from app.agents.tools.todo_tool import delete_project

        result = await delete_project.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            project_id="nonexistent",
        )

        assert result["success"] is True
        # Verify writer was called with "Unknown Project"
        call_args = writer.call_args_list
        assert any("Unknown Project" in str(c) for c in call_args)


# ---------------------------------------------------------------------------
# Tests: get_todos_by_label
# ---------------------------------------------------------------------------


class TestGetTodosByLabel:
    """Tests for the get_todos_by_label tool."""

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.get_todos_by_label_service", new_callable=AsyncMock)
    async def test_happy_path(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        mock_service.return_value = [_make_todo_response(labels=["work"])]

        from app.agents.tools.todo_tool import get_todos_by_label

        result = await get_todos_by_label.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            label="work",
        )

        assert result["error"] is None
        assert result["count"] == 1


# ---------------------------------------------------------------------------
# Tests: get_all_labels
# ---------------------------------------------------------------------------


class TestGetAllLabels:
    """Tests for the get_all_labels tool."""

    @patch(f"{MODULE}.todo_repository.top_labels", new_callable=AsyncMock)
    async def test_happy_path(
        self,
        mock_service: AsyncMock,
    ) -> None:
        mock_service.return_value = [
            TodoLabelCount(name="work", count=3),
            TodoLabelCount(name="personal", count=2),
            TodoLabelCount(name="urgent", count=1),
        ]

        from app.agents.tools.todo_tool import get_all_labels

        result = await get_all_labels.coroutine(config=_make_config())  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime

        assert result["error"] is None
        assert len(result["labels"]) == 3
        mock_service.assert_awaited_once_with(user_id=FAKE_USER_ID, limit=TODO_STATS_LABEL_LIMIT)


# ---------------------------------------------------------------------------
# Tests: bulk_complete_todos
# ---------------------------------------------------------------------------


class TestBulkCompleteTodos:
    """Tests for the bulk_complete_todos tool."""

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.bulk_complete_service", new_callable=AsyncMock)
    async def test_happy_path(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        todos = [
            TodoResponse(
                id=f"t{i}",
                user_id=FAKE_USER_ID,
                title="Done",
                completed=True,
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
            for i in range(1, 4)
        ]
        mock_service.return_value = BulkCompletion(todos=todos, failed=[])

        from app.agents.tools.todo_tool import bulk_complete_todos

        result = await bulk_complete_todos.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            todo_ids=["t1", "t2", "t3"],
        )

        assert result["error"] is None
        assert result["count"] == 3

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.bulk_complete_service", new_callable=AsyncMock)
    async def test_todos_that_could_not_close_are_named_as_still_open(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        mock_service.return_value = BulkCompletion(
            todos=[_make_todo_response(completed=True)], failed=["t2", "t3"]
        )

        from app.agents.tools.todo_tool import bulk_complete_todos

        result = await bulk_complete_todos.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(), todo_ids=["t1", "t2", "t3"]
        )

        assert result["count"] == 1
        assert result["error"] == "Not completed, still open: t2, t3"
        mock_service.assert_awaited_once_with(["t1", "t2", "t3"], FAKE_USER_ID)


# ---------------------------------------------------------------------------
# Tests: bulk_move_todos
# ---------------------------------------------------------------------------


class TestBulkMoveTodos:
    """Tests for the bulk_move_todos tool."""

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.bulk_move_service", new_callable=AsyncMock)
    async def test_happy_path(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        mock_service.return_value = [_make_todo_response(project_id="proj-2")]

        from app.agents.tools.todo_tool import bulk_move_todos

        result = await bulk_move_todos.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            todo_ids=["t1"],
            project_id="proj-2",
        )

        assert result["error"] is None
        assert result["count"] == 1


# ---------------------------------------------------------------------------
# Tests: bulk_delete_todos
# ---------------------------------------------------------------------------


class TestBulkDeleteTodos:
    """Tests for the bulk_delete_todos tool."""

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.bulk_delete_service", new_callable=AsyncMock)
    async def test_happy_path(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        writer = _writer_mock()
        mock_writer_factory.return_value = writer
        mock_service.return_value = BulkOperationResponse(
            success=["t1", "t2"], failed=[], total=2, message="Deleted 2 todos"
        )

        from app.agents.tools.todo_tool import bulk_delete_todos

        result = await bulk_delete_todos.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            todo_ids=["t1", "t2"],
        )

        assert result == {"success": True, "error": None}
        writer.assert_called_once_with(
            {"todo_data": _card(action="delete", message="Deleted 2 tasks")}
        )

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.bulk_delete_service", new_callable=AsyncMock)
    async def test_service_failure(
        self,
        mock_service: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_service.side_effect = Exception("Bulk delete failed")

        from app.agents.tools.todo_tool import bulk_delete_todos

        result = await bulk_delete_todos.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(),
            todo_ids=["t1"],
        )

        assert "Error bulk deleting todos" in result["error"]
        assert result["success"] is False


# ---------------------------------------------------------------------------
# Tests: checklist items
# ---------------------------------------------------------------------------

_ITEM_CREATED_AT = datetime(2026, 6, 15, tzinfo=UTC)


def _checklist_item(item_id: str, title: str, completed: bool = False) -> SubTask:
    return SubTask(id=item_id, title=title, completed=completed, created_at=_ITEM_CREATED_AT)


class TestAddChecklistItem:
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.TodoService.update_todo", new_callable=AsyncMock)
    @patch(f"{MODULE}.get_todo_service", new_callable=AsyncMock)
    async def test_appends_item_streams_the_todo_and_stamps_the_wide_event(
        self,
        mock_get_todo: AsyncMock,
        mock_update: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        writer = _writer_mock()
        mock_writer_factory.return_value = writer
        mock_get_todo.return_value = _make_todo_response(
            subtasks=[_checklist_item("sub-0", "Existing", completed=True)]
        )
        updated = _make_todo_response(title="Groceries")
        mock_update.return_value = updated

        async with captured_wide_event() as event:
            result = await add_checklist_item.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(), todo_id="todo-1", title="Buy milk"
            )

        todo_dict = updated.model_dump(mode="json")
        assert result == {"todo": todo_dict, "error": None}
        assert event["tool"] == {"name": "add_checklist_item", "action": "create"}
        writer.assert_called_once_with(
            {
                "todo_data": _card(
                    todos=[todo_dict],
                    action="update",
                    message="Added checklist item 'Buy milk' to Groceries",
                )
            }
        )
        todo_id, update_data, user_id = mock_update.await_args.args
        assert (todo_id, user_id) == ("todo-1", FAKE_USER_ID)
        assert mock_update.await_args.kwargs == {"by": RUN_ACTOR}
        assert [(s.title, s.completed) for s in update_data.subtasks] == [
            ("Existing", True),
            ("Buy milk", False),
        ]

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.get_todo_service", new_callable=AsyncMock)
    async def test_service_failure_returns_the_error(
        self,
        mock_get_todo: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_get_todo.side_effect = RuntimeError("db down")

        result = await add_checklist_item.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(), todo_id="todo-1", title="Buy milk"
        )

        assert result == {"error": "Error adding checklist item: db down", "todo": None}
        mock_writer_factory.return_value.assert_not_called()


class TestUpdateChecklistItem:
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.TodoService.update_todo", new_callable=AsyncMock)
    @patch(f"{MODULE}.get_todo_service", new_callable=AsyncMock)
    async def test_edits_only_the_target_item_streams_the_todo_and_stamps_the_wide_event(
        self,
        mock_get_todo: AsyncMock,
        mock_update: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        writer = _writer_mock()
        mock_writer_factory.return_value = writer
        mock_get_todo.return_value = _make_todo_response(
            subtasks=[_checklist_item("sub-1", "Original"), _checklist_item("sub-2", "Other")]
        )
        updated = _make_todo_response(title="Groceries")
        mock_update.return_value = updated

        async with captured_wide_event() as event:
            result = await update_checklist_item.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(),
                todo_id="todo-1",
                item_id="sub-1",
                title="Renamed",
                completed=True,
            )

        todo_dict = updated.model_dump(mode="json")
        assert result == {"todo": todo_dict, "error": None}
        assert event["tool"] == {"name": "update_checklist_item", "action": "update"}
        writer.assert_called_once_with(
            {
                "todo_data": _card(
                    todos=[todo_dict],
                    action="update",
                    message="Updated checklist item in Groceries",
                )
            }
        )
        mock_update.assert_awaited_once_with(
            "todo-1",
            TodoUpdateRequest(
                subtasks=[
                    _checklist_item("sub-1", "Renamed", completed=True),
                    _checklist_item("sub-2", "Other"),
                ]
            ),
            FAKE_USER_ID,
            by=RUN_ACTOR,
        )

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.get_todo_service", new_callable=AsyncMock)
    async def test_item_not_found(
        self,
        mock_get_todo: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_get_todo.return_value = _make_todo_response(subtasks=[])

        result = await update_checklist_item.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(), todo_id="todo-1", item_id="nonexistent"
        )

        assert result == {"error": "Checklist item nonexistent not found", "todo": None}

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.get_todo_service", new_callable=AsyncMock)
    async def test_service_failure_returns_the_error(
        self,
        mock_get_todo: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_get_todo.side_effect = RuntimeError("db down")

        result = await update_checklist_item.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(), todo_id="todo-1", item_id="sub-1", completed=True
        )

        assert result == {"error": "Error updating checklist item: db down", "todo": None}
        mock_writer_factory.return_value.assert_not_called()


class TestDeleteChecklistItem:
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.TodoService.update_todo", new_callable=AsyncMock)
    @patch(f"{MODULE}.get_todo_service", new_callable=AsyncMock)
    async def test_removes_only_the_target_item_streams_the_todo_and_stamps_the_wide_event(
        self,
        mock_get_todo: AsyncMock,
        mock_update: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        writer = _writer_mock()
        mock_writer_factory.return_value = writer
        mock_get_todo.return_value = _make_todo_response(
            subtasks=[_checklist_item("sub-1", "Drop me"), _checklist_item("sub-2", "Keep me")]
        )
        updated = _make_todo_response(title="Groceries")
        mock_update.return_value = updated

        async with captured_wide_event() as event:
            result = await delete_checklist_item.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
                config=_make_config(), todo_id="todo-1", item_id="sub-1"
            )

        todo_dict = updated.model_dump(mode="json")
        assert result == {"todo": todo_dict, "error": None}
        assert event["tool"] == {"name": "delete_checklist_item", "action": "delete"}
        writer.assert_called_once_with(
            {
                "todo_data": _card(
                    todos=[todo_dict],
                    action="update",
                    message="Removed checklist item from Groceries",
                )
            }
        )
        mock_update.assert_awaited_once_with(
            "todo-1",
            TodoUpdateRequest(subtasks=[_checklist_item("sub-2", "Keep me")]),
            FAKE_USER_ID,
            by=RUN_ACTOR,
        )

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.get_todo_service", new_callable=AsyncMock)
    async def test_item_not_found(
        self,
        mock_get_todo: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_get_todo.return_value = _make_todo_response(subtasks=[])

        result = await delete_checklist_item.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(), todo_id="todo-1", item_id="nonexistent"
        )

        assert result == {"error": "Checklist item nonexistent not found", "todo": None}

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.get_todo_service", new_callable=AsyncMock)
    async def test_service_failure_returns_the_error(
        self,
        mock_get_todo: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_get_todo.side_effect = RuntimeError("db down")

        result = await delete_checklist_item.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime
            config=_make_config(), todo_id="todo-1", item_id="sub-1"
        )

        assert result == {"error": "Error deleting checklist item: db down", "todo": None}
        mock_writer_factory.return_value.assert_not_called()


# ---------------------------------------------------------------------------
# Tests: get_todos_summary
# ---------------------------------------------------------------------------


class TestGetTodosSummary:
    """Tests for the get_todos_summary tool."""

    @patch(f"{MODULE}.datetime", _UTCOnlyDateTime)
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.todo_responses", new_callable=AsyncMock)
    @patch(f"{MODULE}.get_all_projects_service", new_callable=AsyncMock)
    @patch(f"{MODULE}.todo_repository")
    @patch(f"{MODULE}.TodoService.list_todos", new_callable=AsyncMock)
    async def test_summary_is_built_from_counts_over_every_todo(
        self,
        mock_list: AsyncMock,
        mock_repo: MagicMock,
        mock_all_projects: AsyncMock,
        mock_todo_responses: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        writer = _writer_mock()
        mock_writer_factory.return_value = writer
        pages = _SummaryPages()
        mock_list.side_effect = pages.serve
        mock_repo.compute_stats = AsyncMock(
            return_value=TodoStats(
                total=10,
                completed=4,
                pending=6,
                overdue=1,
                completion_rate=40.0,
                by_project={"p1": 5, "p2": 2},
                pending_by_project={"p1": 3},
            )
        )
        next_doc = object()
        mock_repo.next_due = AsyncMock(return_value=next_doc)
        deadline = _summary_todo("deadline")
        mock_todo_responses.return_value = [deadline]
        mock_all_projects.return_value = [
            _make_project_response(id="p1", name="Work"),
            _make_project_response(id="p2", name="Home"),
            _make_project_response(id="p3", name="Empty"),
        ]

        from app.agents.tools.todo_tool import get_todos_summary

        result = await get_todos_summary.coroutine(config=_make_config())  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime

        expected = {
            "today": pages.bucket("today", has_more=True),
            "overdue": pages.bucket("overdue", has_more=False),
            "upcoming_week": pages.bucket("upcoming", has_more=False),
            "high_priority": pages.bucket("high", has_more=False),
            "recently_completed": {"count": 3, "todos": pages.dumped("completed")},
            "next_deadline": deadline.model_dump(mode="json"),
            "stats": {
                "total": 10,
                "completed": 4,
                "pending": 6,
                "completed_today": 3,
                "overdue": 1,
                "completion_rate": 40.0,
            },
            "by_project": {
                "Work": {"total": 5, "completed": 2, "pending": 3},
                "Home": {"total": 2, "completed": 2, "pending": 0},
                "Empty": {"total": 0, "completed": 0, "pending": 0},
            },
        }
        assert result == {"summary": expected, "error": None}
        writer.assert_called_once_with(
            {"todo_data": _card(summary=expected, action="summary", message=ANY)}
        )
        assert sorted(pages.served) == ["completed", "high", "overdue", "today", "upcoming"]
        mock_repo.compute_stats.assert_awaited_once_with(user_id=FAKE_USER_ID, window=_IST_WINDOW)
        mock_repo.next_due.assert_awaited_once_with(
            FAKE_USER_ID, after=datetime(2026, 6, 15, 2, 0, tzinfo=UTC)
        )
        mock_todo_responses.assert_awaited_once_with(FAKE_USER_ID, [next_doc])
        mock_all_projects.assert_awaited_once_with(FAKE_USER_ID)

    @patch(f"{MODULE}.datetime", _UTCOnlyDateTime)
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.todo_responses", new_callable=AsyncMock)
    @patch(f"{MODULE}.get_all_projects_service", new_callable=AsyncMock)
    @patch(f"{MODULE}.todo_repository")
    @patch(f"{MODULE}.TodoService.list_todos", new_callable=AsyncMock)
    async def test_no_open_deadline_reads_as_none(
        self,
        mock_list: AsyncMock,
        mock_repo: MagicMock,
        mock_all_projects: AsyncMock,
        mock_todo_responses: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_writer_factory.return_value = _writer_mock()
        mock_list.side_effect = _SummaryPages().serve
        mock_repo.compute_stats = AsyncMock(return_value=TodoStats())
        mock_repo.next_due = AsyncMock(return_value=None)
        mock_all_projects.return_value = []

        from app.agents.tools.todo_tool import get_todos_summary

        result = await get_todos_summary.coroutine(config=_make_config())  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime

        assert result["summary"]["next_deadline"] is None
        mock_todo_responses.assert_not_awaited()

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.TodoService.list_todos", new_callable=AsyncMock)
    async def test_service_failure(
        self,
        mock_list: AsyncMock,
        mock_writer_factory: MagicMock,
    ) -> None:
        mock_list.side_effect = Exception("DB down")

        from app.agents.tools.todo_tool import get_todos_summary

        result = await get_todos_summary.coroutine(config=_make_config())  # type: ignore[attr-defined]  # langchain BaseTool exposes .coroutine only at runtime

        assert "Error getting todos summary" in result["error"]
        assert result["summary"] is None


# Prod, Sep 3 2026: "[TOOL] Error creating todo: 'normal' is not a valid Priority" — the
# parameter was typed str, so the model only saw allowed values as prose and guessed a synonym;
# the enum in the schema now refuses the call before the tool body runs.

PRIORITY_TOOL_NAMES = ["create_todo", "list_todos", "update_todo", "semantic_search_todos"]


class TestPriorityIsAnEnumInTheToolSchema:
    @pytest.mark.regression
    @pytest.mark.parametrize("tool_name", PRIORITY_TOOL_NAMES)
    def test_schema_enumerates_the_allowed_values(self, tool_name):
        from app.agents.tools import todo_tool

        schema = getattr(todo_tool, tool_name).tool_call_schema.model_json_schema()
        enum = schema.get("$defs", {}).get("Priority", {}).get("enum")
        assert enum == [p.value for p in Priority], schema["properties"]["priority"]

    @pytest.mark.regression
    async def test_unknown_priority_never_reaches_the_service(self):
        from app.agents.tools.todo_tool import create_todo

        with (
            patch(f"{MODULE}.current_stream_writer"),
            patch(f"{MODULE}.TodoService.create_todo", new=AsyncMock()) as svc,
        ):
            with pytest.raises(ValidationError):
                await create_todo.ainvoke(
                    {"title": "x", "priority": "normal"}, config=_make_config()
                )
        svc.assert_not_awaited()


def _required_args(tool: Any) -> dict[str, None]:
    """Bind every required non-config parameter; the user check runs before any is read."""
    params = inspect.signature(tool.coroutine).parameters.values()
    return {
        p.name: None for p in params if p.name != "config" and p.default is inspect.Parameter.empty
    }


@pytest.mark.parametrize("tool", todo_tool_module.tools, ids=lambda t: t.name)
async def test_a_run_with_no_user_raises_instead_of_returning_a_tool_error(tool: Any) -> None:
    with pytest.raises(RunUserMissingError):
        await tool.coroutine(config={"configurable": {}}, **_required_args(tool))


_REAL = "6ae10080d5575101b9f90861"
_SIBLING = "6ae10081d5575101b9f90862"
# What gpt-5.6-luna sent for _REAL: the sibling's timestamp with _REAL's counter.
_MISCOPIED = "6ae10081d5575101b9f90861"
# MAX_MISCOPIED_ID_CHARS (4) characters from _MISCOPIED: still close enough to name.
_EDGE = "6ae10081d5575101b9f9aaaa"
# One character past the limit: never named.
_FAR = "6ae10081d5575101b9faaaaa"
_NOTE_TAIL = "Copy todo ids exactly as list_todos returns them."


def _users_todos() -> list[TodoResponse]:
    """Return the run user's todos, the shorter id and the far one listed before every near one."""
    return [
        _make_todo_response(id="todo-1", title="short id"),
        _make_todo_response(id=_FAR, title="too far"),
        _make_todo_response(id=_EDGE, title="water the plants"),
        _make_todo_response(id=_SIBLING, title="call the bank"),
        _make_todo_response(id=_REAL, title="renew car insurance"),
    ]


_MISCOPIED_NOTE = (
    f"{_MISCOPIED} matches none of the user's todos. Closest real ids: "
    f'{_SIBLING} ("call the bank"), {_REAL} ("renew car insurance"), '
    f'{_EDGE} ("water the plants"); pick by title. {_NOTE_TAIL}'
)


class TestAnIdThatMatchesNoTodoNamesTheOneMeant:
    """Seen live: delete_todo said only "not found", so the run retried the same miscopied id and told the user the system lost the todo."""

    @patch(f"{MODULE}.get_all_todos_service", new_callable=AsyncMock)
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.TodoService.update_todo", new_callable=AsyncMock)
    async def test_update_todo_names_every_near_todo_nearest_first(
        self,
        mock_update: AsyncMock,
        mock_writer_factory: MagicMock,
        mock_list: AsyncMock,
    ) -> None:
        mock_update.side_effect = TodoNotFoundError(_MISCOPIED)
        mock_list.return_value = _users_todos()

        async with captured_wide_event() as event:
            result = await cast(StructuredTool, todo_tool_module.update_todo).coroutine(
                config=_make_config(), todo_id=_MISCOPIED, title="x"
            )

        assert result == {"error": _MISCOPIED_NOTE, "todo": None}
        mock_list.assert_awaited_once_with(FAKE_USER_ID, limit=100)
        assert event["warnings"] == [
            {
                "msg": f"{LogTag.TOOL} update_todo got an unknown todo id",
                "todo_id": _MISCOPIED,
                "error_type": "TodoNotFoundError",
                "error": f"Todo {_MISCOPIED} not found",
            }
        ]
        mock_writer_factory.return_value.assert_not_called()

    @patch(f"{MODULE}.get_all_todos_service", new_callable=AsyncMock)
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.get_todo_service", new_callable=AsyncMock)
    async def test_delete_todo_points_to_the_closest_real_todo(
        self,
        mock_get_todo: AsyncMock,
        mock_writer_factory: MagicMock,
        mock_list: AsyncMock,
    ) -> None:
        mock_get_todo.side_effect = TodoNotFoundError(_MISCOPIED)
        mock_list.return_value = _users_todos()

        async with captured_wide_event() as event:
            result = await cast(StructuredTool, todo_tool_module.delete_todo).coroutine(
                config=_make_config(), todo_id=_MISCOPIED
            )

        assert result == {"error": _MISCOPIED_NOTE, "success": False}
        mock_list.assert_awaited_once_with(FAKE_USER_ID, limit=100)
        assert event["warnings"] == [
            {
                "msg": f"{LogTag.TOOL} delete_todo got an unknown todo id",
                "todo_id": _MISCOPIED,
                "error_type": "TodoNotFoundError",
                "error": f"Todo {_MISCOPIED} not found",
            }
        ]
        mock_writer_factory.return_value.assert_not_called()

    @patch(f"{MODULE}.get_all_todos_service", new_callable=AsyncMock)
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.bulk_delete_service", new_callable=AsyncMock)
    async def test_bulk_delete_never_reports_an_unmatched_id_as_deleted(
        self,
        mock_bulk: AsyncMock,
        mock_writer_factory: MagicMock,
        mock_list: AsyncMock,
    ) -> None:
        writer = _writer_mock()
        mock_writer_factory.return_value = writer
        unrelated = "000000000000000000000000"
        mock_bulk.return_value = BulkOperationResponse(
            success=[_SIBLING], failed=[_MISCOPIED, unrelated], total=3, message="Deleted 1 todos"
        )
        mock_list.return_value = [_make_todo_response(id=_REAL, title="renew car insurance")]

        async with captured_wide_event() as event:
            result = await cast(StructuredTool, todo_tool_module.bulk_delete_todos).coroutine(
                config=_make_config(), todo_ids=[_SIBLING, _MISCOPIED, unrelated]
            )

        assert result == {
            "success": False,
            "error": (
                f"Deleted 1 of 3. {_MISCOPIED} matches none of the user's todos. "
                f'Closest real ids: {_REAL} ("renew car insurance"); pick by title. '
                f"{unrelated} matches none of the user's todos. {_NOTE_TAIL}"
            ),
        }
        mock_bulk.assert_awaited_once_with([_SIBLING, _MISCOPIED, unrelated], FAKE_USER_ID)
        mock_list.assert_awaited_once_with(FAKE_USER_ID, limit=100)
        writer.assert_called_once_with(
            {"todo_data": _card(action="delete", message="Deleted 1 task")}
        )
        assert event["tool"] == {"name": "bulk_delete_todos", "action": "bulk_delete"}
        assert event["warnings"] == [
            {
                "msg": f"{LogTag.TOOL} bulk_delete_todos got unknown todo ids",
                "todo_count": 3,
                "unknown_count": 2,
            }
        ]


class _ListToolCase(NamedTuple):
    tool: BaseTool
    service: str
    kwargs: dict[str, object]
    action: str
    messages: tuple[str, str]  # for one result, then for two
    returns: type = todo_tool_module.TodoListResult


_LIST_TOOL_CASES = [
    _ListToolCase(
        todo_tool_module.list_todos,
        "get_all_todos_service",
        {},
        "list",
        ("Found 1 task", "Found 2 tasks"),
    ),
    _ListToolCase(
        todo_tool_module.search_todos,
        "search_todos_service",
        {"queries": ["milk"]},
        "search",
        ("Found 1 task across 1 search", "Found 2 tasks across 1 search"),
        todo_tool_module.SearchTodosResult,
    ),
    _ListToolCase(
        todo_tool_module.semantic_search_todos,
        "semantic_search_todos_service",
        {"query": "milk"},
        "search",
        (
            "Found 1 task using AI search for 'milk'",
            "Found 2 tasks using AI search for 'milk'",
        ),
    ),
    _ListToolCase(
        todo_tool_module.get_today_todos,
        "get_todos_by_date_range",
        {},
        "list",
        ("Found 1 task due today", "Found 2 tasks due today"),
    ),
    _ListToolCase(
        todo_tool_module.get_upcoming_todos,
        "get_todos_by_date_range",
        {"days": 3},
        "list",
        (
            "Found 1 upcoming task in the next 3 days",
            "Found 2 upcoming tasks in the next 3 days",
        ),
    ),
    _ListToolCase(
        todo_tool_module.get_todos_by_label,
        "get_todos_by_label_service",
        {"label": "home"},
        "list",
        ("Found 1 task with label 'home'", "Found 2 tasks with label 'home'"),
    ),
    _ListToolCase(
        todo_tool_module.bulk_move_todos,
        "bulk_move_service",
        {"todo_ids": ["todo-0", "todo-1"], "project_id": "proj-2"},
        "update",
        ("Moved 1 task to project", "Moved 2 tasks to project"),
    ),
]


class TestEveryTodoToolStreamsWhatItActedOn:
    """Each tool's todo_data card carries what it returned, under a count-agreeing heading."""

    @pytest.mark.parametrize("case", _LIST_TOOL_CASES, ids=lambda c: c.tool.name)
    @pytest.mark.parametrize("count", [1, 2])
    async def test_a_list_tool_streams_its_results(self, case: _ListToolCase, count: int) -> None:
        todos = [_make_todo_response(id=f"todo-{i}") for i in range(count)]
        writer = _writer_mock()
        with (
            patch(f"{MODULE}.current_stream_writer", return_value=writer),
            patch(f"{MODULE}.{case.service}", AsyncMock(return_value=todos)),
        ):
            await tool_coroutine(case.tool, case.returns)(config=_make_config(), **case.kwargs)

        writer.assert_called_once_with(
            {
                "todo_data": _card(
                    todos=[t.model_dump(mode="json") for t in todos],
                    action=case.action,
                    message=case.messages[count - 1],
                )
            }
        )

    @pytest.mark.parametrize("count", [1, 2])
    async def test_bulk_complete_streams_the_todos_it_closed(self, count: int) -> None:
        todos = [_make_todo_response(id=f"todo-{i}", completed=True) for i in range(count)]
        writer = _writer_mock()
        with (
            patch(f"{MODULE}.current_stream_writer", return_value=writer),
            patch(
                f"{MODULE}.bulk_complete_service",
                AsyncMock(return_value=BulkCompletion(todos=todos, failed=[])),
            ),
        ):
            await tool_coroutine(
                todo_tool_module.bulk_complete_todos, todo_tool_module.TodoListResult
            )(config=_make_config(), todo_ids=[t.id for t in todos])

        writer.assert_called_once_with(
            {
                "todo_data": _card(
                    todos=[t.model_dump(mode="json") for t in todos],
                    action="update",
                    message=("Completed 1 task", "Completed 2 tasks")[count - 1],
                )
            }
        )

    async def test_create_todo_streams_the_created_todo(self) -> None:
        todo = _make_todo_response(title="Buy milk")
        writer = _writer_mock()
        with (
            patch(f"{MODULE}.current_stream_writer", return_value=writer),
            patch(f"{MODULE}.TodoService.create_todo", AsyncMock(return_value=todo)),
        ):
            await tool_coroutine(todo_tool_module.create_todo, todo_tool_module.TodoResult)(
                config=_make_config(), title="Buy milk"
            )

        writer.assert_called_once_with(
            {
                "todo_data": _card(
                    todos=[todo.model_dump(mode="json")],
                    action="create",
                    message="Created task: Buy milk",
                )
            }
        )

    async def test_update_todo_streams_the_updated_todo(self) -> None:
        todo = _make_todo_response(title="Buy oat milk")
        writer = _writer_mock()
        with (
            patch(f"{MODULE}.current_stream_writer", return_value=writer),
            patch(f"{MODULE}.TodoService.update_todo", AsyncMock(return_value=todo)),
        ):
            await tool_coroutine(todo_tool_module.update_todo, todo_tool_module.TodoResult)(
                config=_make_config(), todo_id="todo-1", title="Buy oat milk"
            )

        writer.assert_called_once_with(
            {
                "todo_data": _card(
                    todos=[todo.model_dump(mode="json")],
                    action="update",
                    message="Updated task: Buy oat milk",
                )
            }
        )

    async def test_create_project_streams_the_created_project(self) -> None:
        project = _make_project_response(name="Home")
        writer = _writer_mock()
        with (
            patch(f"{MODULE}.current_stream_writer", return_value=writer),
            patch(f"{MODULE}.create_project_service", AsyncMock(return_value=project)),
        ):
            await tool_coroutine(todo_tool_module.create_project, todo_tool_module.ProjectResult)(
                config=_make_config(), name="Home"
            )

        writer.assert_called_once_with(
            {
                "todo_data": _card(
                    projects=[project.model_dump(mode="json")],
                    action="create",
                    message="Created project: Home",
                )
            }
        )

    async def test_update_project_streams_the_updated_project(self) -> None:
        project = _make_project_response(name="Errands")
        writer = _writer_mock()
        with (
            patch(f"{MODULE}.current_stream_writer", return_value=writer),
            patch(f"{MODULE}.update_project_service", AsyncMock(return_value=project)),
        ):
            await tool_coroutine(todo_tool_module.update_project, todo_tool_module.ProjectResult)(
                config=_make_config(), project_id="proj-1", name="Errands"
            )

        writer.assert_called_once_with(
            {
                "todo_data": _card(
                    projects=[project.model_dump(mode="json")],
                    action="update",
                    message="Updated project: Errands",
                )
            }
        )

    @pytest.mark.parametrize("count", [1, 2])
    async def test_list_projects_reads_the_run_users_projects_on_their_day(
        self, count: int
    ) -> None:
        projects = [_make_project_response(id=f"proj-{i}") for i in range(count)]
        writer = _writer_mock()
        with (
            patch(f"{MODULE}.datetime", _UTCOnlyDateTime),
            patch(f"{MODULE}.current_stream_writer", return_value=writer),
            patch(
                f"{MODULE}.get_all_projects_service", AsyncMock(return_value=projects)
            ) as get_projects,
            patch(
                f"{MODULE}.todo_repository.compute_stats",
                AsyncMock(return_value=TodoStats(by_project={"proj-0": 2})),
            ) as compute_stats,
        ):
            await tool_coroutine(
                todo_tool_module.list_projects, todo_tool_module.ProjectListResult
            )(config=_make_config())

        get_projects.assert_awaited_once_with(FAKE_USER_ID)
        compute_stats.assert_awaited_once_with(user_id=FAKE_USER_ID, window=_IST_WINDOW)
        writer.assert_called_once_with(
            {
                "todo_data": _card(
                    projects=[p.model_dump(mode="json") for p in projects],
                    project_completion={"proj-0": 100},
                    action="list",
                    message=("You have 1 project", "You have 2 projects")[count - 1],
                )
            }
        )
