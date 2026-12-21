"""Unit tests for tracked_lifecycle: completing a tracked todo and queueing its runs."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
import time_machine

from app.constants.todos import (
    GAIA_TRACKED_LABEL,
    SUB_TODO_PARENT_WAKE_DELAY,
    TodoActivityEvent,
    TodoCompleter,
    WaitingOn,
)
from app.models.todo_models import TodoDocument, TodoUpdate
from app.services.todos.tracked_lifecycle import complete_tracked_todo, schedule_execution
from app.utils.occurrence import occurrence_stamp
from tests.factories import make_todo

pytestmark = pytest.mark.unit

_MOD = "app.services.todos.tracked_lifecycle"
USER_ID = "507f1f77bcf86cd799439011"
TODO_ID = "todo-1"
_PARENT_ID = "66f838cc8829054e5f10e401"
_CHILD_ID = "66f838cc8829054e5f10e402"


def _todo_doc(**overrides: object) -> TodoDocument:
    fields: dict[str, object] = {
        "id": TODO_ID,
        "vfs_path": f"/workspace/gaia-tasks/{TODO_ID}",
        **overrides,
    }
    title = str(fields.pop("title", "Prepare Q3 report"))
    return make_todo(title, GAIA_TRACKED_LABEL, user_id=USER_ID, **fields)


def _parent(**overrides: object) -> TodoDocument:
    return _todo_doc(id=_PARENT_ID, title="Inbox desk", **overrides)


def _child(**overrides: object) -> TodoDocument:
    fields: dict[str, object] = {"id": _CHILD_ID, "title": "Reply to Sam"}
    fields.update(overrides)
    return _todo_doc(parent_todo_id=_PARENT_ID, **fields)


@pytest.fixture
def mock_repo():
    with patch(f"{_MOD}.todo_repository") as m:
        m.get = AsyncMock(return_value=None)
        m.update = AsyncMock(return_value=None)
        m.find_sub_todos = AsyncMock(return_value=[])
        yield m


@pytest.fixture
def mock_deps():
    with (
        patch(f"{_MOD}.schedule_gaia_tasks_sync", new_callable=MagicMock) as m_sync,
        patch(f"{_MOD}.RedisPoolManager.get_pool", new_callable=AsyncMock) as m_pool,
        patch(f"{_MOD}.teardown_subscriptions", new_callable=AsyncMock) as m_teardown,
        patch(f"{_MOD}.record_todo_activity", new_callable=AsyncMock) as m_record,
    ):
        yield SimpleNamespace(sync=m_sync, pool=m_pool, teardown=m_teardown, record=m_record)


class TestCompletingAParentCompletesItsSubTodos:
    """A sub-todo does not outlive its parent: completion goes through the one completion path."""

    async def test_each_open_sub_todo_is_completed_and_stops_watching(self, mock_repo, mock_deps):
        docs = {_PARENT_ID: _parent(), _CHILD_ID: _child()}
        mock_repo.get.side_effect = lambda todo_id, user_id: docs.get(todo_id)
        mock_repo.find_sub_todos.side_effect = lambda user_id, parent_ids: (
            [docs[_CHILD_ID]] if parent_ids == [_PARENT_ID] else []
        )

        async def _write(todo_id: str, *, user_id: str, update: object) -> None:
            docs[todo_id] = docs[todo_id].model_copy(update={"completed": True})

        mock_repo.update.side_effect = _write

        await complete_tracked_todo(_PARENT_ID, USER_ID, "Desk retired", by=TodoCompleter.GAIA)

        completed = [c.args[0] for c in mock_repo.update.await_args_list]
        assert completed == [_CHILD_ID, _PARENT_ID]
        assert [c.kwargs["update"].completed_by for c in mock_repo.update.await_args_list] == [
            TodoCompleter.GAIA,
            TodoCompleter.GAIA,
        ]
        assert [c.args[0] for c in mock_deps.teardown.await_args_list] == [_CHILD_ID, _PARENT_ID]
        child_entry = mock_deps.record.await_args_list[0].args
        assert child_entry == (
            _CHILD_ID,
            USER_ID,
            TodoActivityEvent.COMPLETED,
            {"by": "gaia", "with_parent": _PARENT_ID},
        )
        assert mock_repo.find_sub_todos.await_args_list[0] == call(USER_ID, [_PARENT_ID])

    async def test_a_sub_todo_already_completed_is_left_alone(self, mock_repo, mock_deps):
        docs = {_PARENT_ID: _parent(), _CHILD_ID: _child(completed=True)}
        mock_repo.get.side_effect = lambda todo_id, user_id: docs.get(todo_id)
        mock_repo.find_sub_todos.return_value = [docs[_CHILD_ID]]

        await complete_tracked_todo(_PARENT_ID, USER_ID, "Desk retired", by=TodoCompleter.GAIA)

        assert [c.args[0] for c in mock_repo.update.await_args_list] == [_PARENT_ID]

    async def test_a_sub_todo_created_while_the_parent_closes_is_completed_too(
        self, mock_repo, mock_deps
    ):
        docs = {_PARENT_ID: _parent(), _CHILD_ID: _child()}
        mock_repo.get.side_effect = lambda todo_id, user_id: docs.get(todo_id)
        mock_repo.find_sub_todos.side_effect = [[], [docs[_CHILD_ID]], [], []]

        await complete_tracked_todo(_PARENT_ID, USER_ID, "Desk retired", by=TodoCompleter.GAIA)

        assert [c.args[0] for c in mock_repo.update.await_args_list] == [_PARENT_ID, _CHILD_ID]
        assert mock_repo.update.await_args_list[1].kwargs["update"].completed_by is (
            TodoCompleter.GAIA
        )
        assert mock_deps.record.await_args_list[1] == call(
            _CHILD_ID,
            USER_ID,
            TodoActivityEvent.COMPLETED,
            {"by": "gaia", "with_parent": _PARENT_ID},
        )


class TestCompletionIsStampedOnTheOwnersTodo:
    async def test_completed_at_is_the_utc_moment_and_the_write_is_scoped_to_the_owner(
        self, mock_repo, mock_deps
    ):
        mock_repo.get.return_value = _todo_doc()
        frozen = datetime(2026, 3, 4, 5, 6, tzinfo=UTC)

        with time_machine.travel(frozen, tick=False):
            await complete_tracked_todo(TODO_ID, USER_ID, "Report sent", by=TodoCompleter.USER)

        write = mock_repo.update.await_args
        assert write.args[0] == TODO_ID
        assert write.kwargs["user_id"] == USER_ID
        assert write.kwargs["update"].completed_at == frozen
        assert write.kwargs["update"].completed_at.tzinfo is not None


class TestACompletedSubTodoReportsToItsParent:
    async def test_the_parents_timeline_gets_the_sub_todos_outcome(self, mock_repo, mock_deps):
        mock_repo.get.return_value = _child()

        await complete_tracked_todo(
            _CHILD_ID, USER_ID, "Sam confirmed Friday", by=TodoCompleter.GAIA
        )

        assert mock_deps.record.await_args_list == [
            call(
                _CHILD_ID,
                USER_ID,
                TodoActivityEvent.COMPLETED,
                {"by": "gaia", "summary": "Sam confirmed Friday"},
            ),
            call(
                _PARENT_ID,
                USER_ID,
                TodoActivityEvent.SUB_TODO_COMPLETED,
                {"todo": _CHILD_ID, "title": "Reply to Sam", "summary": "Sam confirmed Friday"},
            ),
        ]

    async def test_a_top_level_todo_reports_nowhere(self, mock_repo, mock_deps):
        mock_repo.get.return_value = _parent()

        await complete_tracked_todo(_PARENT_ID, USER_ID, "Desk retired", by=TodoCompleter.GAIA)

        assert mock_deps.record.await_args_list == [
            call(
                _PARENT_ID,
                USER_ID,
                TodoActivityEvent.COMPLETED,
                {"by": "gaia", "summary": "Desk retired"},
            )
        ]


class TestACompletedSubTodoWakesAParentThatWaitsOnIt:
    @pytest.fixture
    def parents(self, mock_repo):
        """Serve the child by id and the parent as the test sets it up."""
        docs = {_CHILD_ID: _child(), _PARENT_ID: _parent()}
        mock_repo.get.side_effect = lambda todo_id, user_id: docs[todo_id]
        return docs

    @pytest.fixture
    def armed(self):
        with patch(f"{_MOD}.schedule_execution", AsyncMock()) as armed:
            yield armed

    async def test_the_parent_runs_soon_after_instead_of_at_its_backup_check(
        self, mock_repo, mock_deps, parents, armed
    ):
        """Seen in real use: a parent waiting on its sub-todos only heard of a finished one at its next run."""
        frozen = datetime(2026, 11, 6, 9, 0, tzinfo=UTC)
        parents[_PARENT_ID] = _parent(
            waiting_on=WaitingOn.SUB_TODOS, scheduled_at=frozen + timedelta(days=5)
        )

        with time_machine.travel(frozen, tick=False):
            await complete_tracked_todo(_CHILD_ID, USER_ID, "Sam confirmed", by=TodoCompleter.GAIA)

        wake_at = frozen + SUB_TODO_PARENT_WAKE_DELAY
        assert call(_PARENT_ID, user_id=USER_ID) in mock_repo.get.await_args_list
        assert mock_repo.update.await_args_list[-1] == call(
            _PARENT_ID, user_id=USER_ID, update=TodoUpdate(scheduled_at=wake_at)
        )
        armed.assert_awaited_once_with(_PARENT_ID, wake_at)

    async def test_a_parent_waiting_on_something_else_is_left_alone(
        self, mock_repo, mock_deps, parents, armed
    ):
        parents[_PARENT_ID] = _parent(
            waiting_on=WaitingOn.TIME, scheduled_at=datetime.now(UTC) + timedelta(days=5)
        )

        await complete_tracked_todo(_CHILD_ID, USER_ID, "Sam confirmed", by=TodoCompleter.GAIA)

        armed.assert_not_awaited()
        assert _PARENT_ID not in [c.args[0] for c in mock_repo.update.await_args_list]

    async def test_a_parent_already_due_sooner_is_not_pushed_later(
        self, mock_repo, mock_deps, parents, armed
    ):
        parents[_PARENT_ID] = _parent(
            waiting_on=WaitingOn.SUB_TODOS, scheduled_at=datetime.now(UTC) + timedelta(seconds=5)
        )

        await complete_tracked_todo(_CHILD_ID, USER_ID, "Sam confirmed", by=TodoCompleter.GAIA)

        armed.assert_not_awaited()

    async def test_a_parent_due_exactly_at_the_wake_time_is_left_as_it_is(
        self, mock_repo, mock_deps, parents, armed
    ):
        frozen = datetime(2026, 11, 6, 9, 0, tzinfo=UTC)
        parents[_PARENT_ID] = _parent(
            waiting_on=WaitingOn.SUB_TODOS, scheduled_at=frozen + SUB_TODO_PARENT_WAKE_DELAY
        )

        with time_machine.travel(frozen, tick=False):
            await complete_tracked_todo(_CHILD_ID, USER_ID, "Sam confirmed", by=TodoCompleter.GAIA)

        armed.assert_not_awaited()
        assert _PARENT_ID not in [c.args[0] for c in mock_repo.update.await_args_list]

    async def test_a_parent_that_is_already_closed_is_left_alone(
        self, mock_repo, mock_deps, parents, armed
    ):
        parents[_PARENT_ID] = _parent(waiting_on=WaitingOn.SUB_TODOS, completed=True)

        await complete_tracked_todo(_CHILD_ID, USER_ID, "Sam confirmed", by=TodoCompleter.GAIA)

        armed.assert_not_awaited()


class TestCompleteTrackedTodo:
    async def test_false_for_missing_todo(self, mock_repo, mock_deps):
        assert await complete_tracked_todo(TODO_ID, USER_ID, "done", by=TodoCompleter.GAIA) is False
        mock_deps.record.assert_not_awaited()

    async def test_idempotent_for_already_completed(self, mock_repo, mock_deps):
        mock_repo.get.return_value = _todo_doc(completed=True)

        assert await complete_tracked_todo(TODO_ID, USER_ID, "done", by=TodoCompleter.GAIA) is True
        mock_deps.record.assert_not_awaited()
        mock_repo.update.assert_not_awaited()

    async def test_a_reason_is_recorded_as_its_own_fact(self, mock_repo, mock_deps):
        mock_repo.get.return_value = _todo_doc()

        await complete_tracked_todo(
            TODO_ID, USER_ID, None, by=TodoCompleter.SYSTEM, reason="expired"
        )

        mock_deps.record.assert_awaited_once_with(
            TODO_ID, USER_ID, TodoActivityEvent.COMPLETED, {"by": "system", "reason": "expired"}
        )

    async def test_appends_log_marks_completed_and_keeps_its_folder_label(
        self, mock_repo, mock_deps
    ):
        mock_repo.get.return_value = _todo_doc()

        ok = await complete_tracked_todo(TODO_ID, USER_ID, "Wrapped it up", by=TodoCompleter.GAIA)

        assert ok is True
        assert mock_repo.get.await_args_list[0] == call(TODO_ID, user_id=USER_ID)
        mock_deps.record.assert_awaited_once_with(
            TODO_ID,
            USER_ID,
            TodoActivityEvent.COMPLETED,
            {"by": "gaia", "summary": "Wrapped it up"},
        )

        update = mock_repo.update.await_args.kwargs["update"]
        assert update.completed is True
        assert update.completed_at is not None
        assert update.vfs_path == f"/workspace/gaia-tasks/{TODO_ID}"
        mock_deps.sync.assert_called_once_with(USER_ID)

    @pytest.mark.parametrize("by", list(TodoCompleter))
    async def test_the_completion_records_who_finished_it(self, mock_repo, mock_deps, by):
        mock_repo.get.return_value = _todo_doc()

        await complete_tracked_todo(TODO_ID, USER_ID, "done", by=by)

        assert mock_repo.update.await_args.kwargs["update"].completed_by is by

    async def test_completion_stops_the_todo_watching(self, mock_repo, mock_deps):
        # Teardown lives inside completion rather than at its callers (tool, sweep,
        # worker) so no completion path can forget it and strand a live trigger.
        mock_repo.get.return_value = _todo_doc()

        await complete_tracked_todo(TODO_ID, USER_ID, "done", by=TodoCompleter.GAIA)

        mock_deps.teardown.assert_awaited_once_with(TODO_ID, USER_ID, reason="completed")

    async def test_an_already_completed_todo_does_not_tear_down_again(self, mock_repo, mock_deps):
        mock_repo.get.return_value = _todo_doc(completed=True)

        await complete_tracked_todo(TODO_ID, USER_ID, "done", by=TodoCompleter.GAIA)

        mock_deps.teardown.assert_not_awaited()

    async def test_missing_vfs_path_falls_back_to_derived_workspace_label(
        self, mock_repo: MagicMock, mock_deps: SimpleNamespace
    ) -> None:
        """A doc with no stored label must get the derived /workspace-scoped one — never None, never derived from the wrong id."""
        mock_repo.get.return_value = _todo_doc(vfs_path=None)

        ok = await complete_tracked_todo(TODO_ID, USER_ID, "done", by=TodoCompleter.GAIA)

        assert ok is True
        update = mock_repo.update.await_args.kwargs["update"]
        assert update.vfs_path == f"/workspace/gaia-tasks/{TODO_ID}"

    async def test_legacy_user_scoped_label_is_healed_on_completion(
        self, mock_repo: MagicMock, mock_deps: SimpleNamespace
    ) -> None:
        """A doc still storing the host-side /users/<uid> label must not have it persisted back on completion."""
        mock_repo.get.return_value = _todo_doc(vfs_path=f"/users/{USER_ID}/todos/{TODO_ID}")

        ok = await complete_tracked_todo(TODO_ID, USER_ID, "done", by=TodoCompleter.GAIA)

        assert ok is True
        update = mock_repo.update.await_args.kwargs["update"]
        assert update.vfs_path == f"/workspace/gaia-tasks/{TODO_ID}"


class TestScheduleExecution:
    async def test_the_job_is_armed_for_its_occurrence(self, mock_repo, mock_deps):
        pool = AsyncMock()
        mock_deps.pool.return_value = pool
        when = datetime.now(UTC) + timedelta(hours=1)

        ok = await schedule_execution(TODO_ID, when)

        assert ok is True
        # enqueue_worker_job may stamp the caller's _gaia_trace_id kwarg when
        # an ambient wide-event trace is active (the full suite leaks one
        # into this worker) — pin the job contract, not the trace.
        pool.enqueue_job.assert_awaited_once()
        args, kwargs = pool.enqueue_job.await_args
        stamp = occurrence_stamp(when)
        assert args == ("execute_tracked_todo", TODO_ID)
        assert kwargs["scheduled_for"] == stamp
        # One job id per occurrence: a repeat enqueue for it dedupes in ARQ.
        assert kwargs["_job_id"] == f"execute_tracked_todo:{TODO_ID}:{stamp}"
        assert kwargs["_defer_until"] == when

    async def test_a_delayed_fire_keeps_the_occurrence_it_is_for(self, mock_repo, mock_deps):
        pool = AsyncMock()
        mock_deps.pool.return_value = pool
        due = datetime.now(UTC) - timedelta(minutes=5)
        later = datetime.now(UTC) + timedelta(seconds=30)

        await schedule_execution(TODO_ID, due, defer_until=later)

        kwargs = pool.enqueue_job.await_args.kwargs
        assert kwargs["scheduled_for"] == occurrence_stamp(due)
        assert kwargs["_defer_until"] == later

    async def test_a_naive_time_is_stamped_as_the_utc_instant_the_db_stores(
        self, mock_repo, mock_deps
    ):
        pool = AsyncMock()
        mock_deps.pool.return_value = pool
        naive = datetime(2026, 9, 27, 10, 0, 0)

        await schedule_execution(TODO_ID, naive)

        aware = naive.replace(tzinfo=UTC)
        kwargs = pool.enqueue_job.await_args.kwargs
        assert kwargs["scheduled_for"] == occurrence_stamp(aware)
        # A naive defer time would be read as the worker's local time, not UTC.
        assert kwargs["_defer_until"] == aware

    async def test_false_when_the_occurrence_is_already_queued(self, mock_repo, mock_deps):
        pool = AsyncMock()
        pool.enqueue_job.return_value = None
        mock_deps.pool.return_value = pool

        assert await schedule_execution(TODO_ID, datetime.now(UTC)) is False

    async def test_a_queue_failure_propagates(self, mock_repo, mock_deps):
        """Every caller persisted scheduled_at first; hiding the failure hid a todo that never runs."""
        mock_deps.pool.side_effect = RuntimeError("redis down")

        with pytest.raises(RuntimeError, match="redis down"):
            await schedule_execution(TODO_ID, datetime.now(UTC))
