"""Unit tests for tracked_todo_service (GAIA working-memory todo lifecycle).

Covers the VFS label + canvas/log persistence + pgvector indexing pipeline,
completion/archival, and the context-summary renderers the agent sees.
"""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch
from zoneinfo import ZoneInfo

import pytest
import time_machine

from app.constants import todos as todo_constants
from app.constants.todos import (
    ACTION_NEEDED_LABEL,
    ACTIVE_TRACKED_SUMMARY_LIMIT,
    CANVAS_CURRENT_STATE_SECTION,
    CANVAS_DONE_WHEN_SECTION,
    CANVAS_EVIDENCE_SECTION,
    CANVAS_SECTIONS,
    GAIA_TRACKED_LABEL,
    MAX_NEXT_CHECK_AHEAD,
    REOPEN_CLEARED_SCHEDULE_FIELDS,
    REOPEN_RESET_COUNTERS,
    SUB_TODO_PARENT_WAKE_DELAY,
    TodoActivityEvent,
    TodoCompleter,
    WaitingOn,
)
from app.constants.triggers import GMAIL_EMAIL_SENT_TRIGGER_NAME, GMAIL_NEW_MESSAGE_TRIGGER_NAME
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.errors import AlreadyExistsError
from app.models.briefing_state_models import BriefingStateDocument
from app.models.scheduler_models import DeactivationReason
from app.models.todo_models import (
    ExternalRef,
    ExternalRefSource,
    Priority,
    TodoDocument,
    TodoModel,
    TodoResponse,
    TodoUpdate,
)
from app.models.trigger_subscription_models import (
    ConditionOperator,
    SubscriptionAction,
    SubscriptionCondition,
    SubscriptionResolution,
    TriggerSubscription,
)
from app.models.user_models import UserDocument
from app.services.canvas_markdown import normalize_canvas, section_body
from app.services.todos import errors as todo_errors
from app.services.todos.errors import (
    CanvasShapeError,
    ExternalRefTakenError,
    SubTodoParentError,
)
from app.services.todos.open_state import require_open_state
from app.services.tracked_todo_service import (
    CANVAS_TEMPLATE,
    TrackedTodoService,
    _reconcile_parent_completion,
    require_sub_todo_parent,
    starting_canvas,
    tracked_todo_service,
)
from app.services.triggers.subscription_service import SubscriptionError
from app.utils.occurrence import occurrence_stamp
from app.workers.brief_slots import slot_minute
from shared.py.analytics import UserId
from tests.helpers import captured_wide_event

_MOD = "app.services.tracked_todo_service"
USER_ID = "507f1f77bcf86cd799439011"
TODO_ID = "todo-1"


def _todo_doc(**overrides: object) -> TodoDocument:
    now = datetime.now(UTC)
    data: dict[str, object] = {
        "id": TODO_ID,
        "user_id": USER_ID,
        "title": "Prepare Q3 report",
        "labels": [GAIA_TRACKED_LABEL, "work"],
        "vfs_path": f"/workspace/gaia-tasks/{TODO_ID}",
        "canvas_content": "# Prepare Q3 report\n\n## Key Details\nthread: abc123\n\n## Timeline\n- step one\n",
        "log_content": "# System Log\n",
        "completed": False,
        "created_at": now - timedelta(days=2),
        "updated_at": now - timedelta(hours=1),
        "due_date": None,
    }
    data.update(overrides)
    return TodoDocument.model_validate(data)


def _todo_response(**overrides: object) -> TodoResponse:
    now = datetime.now(UTC)
    data: dict[str, object] = {
        "id": TODO_ID,
        "user_id": USER_ID,
        "title": "Prepare Q3 report",
        "created_at": now,
        "updated_at": now,
    }
    data.update(overrides)
    return TodoResponse.model_validate(data)


@pytest.fixture
def mock_repo():
    with patch(f"{_MOD}.todo_repository") as m:
        m.get = AsyncMock(return_value=None)
        m.update = AsyncMock(return_value=None)
        m.list_active_tracked = AsyncMock(return_value=[])
        m.find_latest_by_external_ref = AsyncMock(return_value=None)
        m.find_sub_todos = AsyncMock(return_value=[])
        m.count_open_sub_todos = AsyncMock(return_value={})
        yield m


@pytest.fixture
def mock_deps():
    with (
        patch(f"{_MOD}.TodoService.create_todo", new_callable=AsyncMock) as m_create,
        patch(f"{_MOD}.update_canvas_embedding", new_callable=AsyncMock) as m_store,
        patch(f"{_MOD}.set_canvas_completed", new_callable=AsyncMock) as m_mark,
        patch(f"{_MOD}.schedule_gaia_tasks_sync", new_callable=MagicMock) as m_sync,
        patch(f"{_MOD}.RedisPoolManager.get_pool", new_callable=AsyncMock) as m_pool,
        # create=True: append_activity is imported into the service only on
        # this branch. The regression lane runs these tests against base,
        # where the name is absent, and an erroring fixture is not proof.
        patch(f"{_MOD}.append_activity", new_callable=AsyncMock, create=True) as m_append_activity,
        patch(f"{_MOD}.append_log", new_callable=AsyncMock) as m_append_log,
        patch(f"{_MOD}.teardown_subscriptions", new_callable=AsyncMock) as m_teardown,
        patch(f"{_MOD}.record_todo_activity", new_callable=AsyncMock) as m_record,
        # Most tests pin what a create writes, not the next-step rule; the class that
        # pins the rule points this at the real check.
        patch(f"{_MOD}.require_open_state") as m_open_state,
    ):
        yield SimpleNamespace(
            open_state=m_open_state,
            create=m_create,
            store=m_store,
            mark=m_mark,
            sync=m_sync,
            pool=m_pool,
            append_activity=m_append_activity,
            append_log=m_append_log,
            teardown=m_teardown,
            record=m_record,
        )


_THREAD = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="thread-1")
_REGISTER = "app.services.todos.external_ref_watch.register_subscription"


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


@pytest.fixture
def watch():
    with (
        patch(_REGISTER, new_callable=AsyncMock, side_effect=_registered) as m_register,
        patch(
            "app.services.todos.external_ref_watch.unregister_subscription", new_callable=AsyncMock
        ) as m_unregister,
        patch(f"{_MOD}.TodoService.delete_todo", new_callable=AsyncMock) as m_delete,
    ):
        yield SimpleNamespace(register=m_register, unregister=m_unregister, delete=m_delete)


_KOLKATA = "Asia/Kolkata"
# Wednesday 14 Oct 2026, 07:00 in Kolkata: the daily brief's slot today is still ahead.
_MORNING = datetime(2026, 10, 14, 1, 30, tzinfo=UTC)


@pytest.fixture
def user_clock():
    """Give a Kolkata user on the default briefs, whose daily brief lands 08:00 plus their slot minute."""
    user = UserDocument(id=USER_ID, timezone=_KOLKATA)
    with (
        patch(f"{_MOD}.user_repository") as users,
        patch(f"{_MOD}.briefing_state_repository") as states,
    ):
        users.get = AsyncMock(return_value=user)
        states.state_for = AsyncMock(return_value=BriefingStateDocument(user_id=USER_ID))
        yield user


class TestAnEmailTodoActsWhenItCanFinish:
    """An action-needed email todo is checked at its email's own deadline, else with the next brief."""

    async def _first_check(
        self,
        mock_deps: SimpleNamespace,
        scheduled_at: datetime | None = None,
        due_date: datetime | None = None,
    ) -> datetime | None:
        mock_deps.create.return_value = _todo_response()
        await TrackedTodoService.create_tracked_todo(
            USER_ID,
            "Google Cloud",
            labels=[ACTION_NEEDED_LABEL],
            external_ref=_THREAD,
            schedule=TodoUpdate(scheduled_at=scheduled_at, due_date=due_date),
        )
        return mock_deps.create.await_args.args[0].scheduled_at

    @time_machine.travel(_MORNING)
    async def test_a_guessed_fixed_hour_gives_way_to_the_next_brief(
        self, mock_repo, mock_deps, watch, user_clock
    ):
        guessed = datetime(2026, 10, 15, 3, 30, tzinfo=UTC)  # 09:00 tomorrow, the Dec 10 shape

        first_check = await self._first_check(mock_deps, scheduled_at=guessed)

        brief = slot_minute(user_clock.id)
        assert first_check == datetime(2026, 10, 14, 8, brief, tzinfo=ZoneInfo(_KOLKATA))

    @time_machine.travel(_MORNING)
    async def test_the_emails_own_deadline_still_ahead_is_when_it_is_checked(
        self, mock_repo, mock_deps, watch, user_clock
    ):
        deadline = datetime(2026, 10, 20, 12, tzinfo=UTC)

        first_check = await self._first_check(
            mock_deps, scheduled_at=datetime(2026, 10, 15, 3, 30, tzinfo=UTC), due_date=deadline
        )

        assert first_check == deadline

    @time_machine.travel(_MORNING)
    async def test_a_deadline_already_past_waits_for_the_next_brief(
        self, mock_repo, mock_deps, watch, user_clock
    ):
        first_check = await self._first_check(
            mock_deps, due_date=datetime(2026, 10, 13, 12, tzinfo=UTC)
        )

        assert first_check == datetime(
            2026, 10, 14, 8, slot_minute(user_clock.id), tzinfo=ZoneInfo(_KOLKATA)
        )

    @time_machine.travel(_MORNING, tick=False)
    async def test_a_deadline_beyond_the_next_check_limit_is_checked_at_the_limit(
        self, mock_repo, mock_deps, watch, user_clock
    ):
        """Regression: a renewal due next month overwrote the check with a date require_open_state refuses."""
        deadline = _MORNING + MAX_NEXT_CHECK_AHEAD + timedelta(days=20)

        first_check = await self._first_check(mock_deps, due_date=deadline)

        assert first_check == _MORNING + MAX_NEXT_CHECK_AHEAD

    @time_machine.travel(_MORNING, tick=False)
    async def test_a_deadline_that_is_this_instant_is_not_ahead(
        self, mock_repo, mock_deps, watch, user_clock
    ):
        first_check = await self._first_check(mock_deps, due_date=_MORNING)

        assert first_check == datetime(
            2026, 10, 14, 8, slot_minute(user_clock.id), tzinfo=ZoneInfo(_KOLKATA)
        )

    @time_machine.travel(_MORNING)
    async def test_the_brief_is_read_for_this_user_only(
        self, mock_repo, mock_deps, watch, user_clock
    ):
        with (
            patch(f"{_MOD}.user_repository.get", AsyncMock(return_value=user_clock)) as get_user,
            patch(
                f"{_MOD}.briefing_state_repository.state_for",
                AsyncMock(return_value=BriefingStateDocument(user_id=USER_ID)),
            ) as state_for,
        ):
            await self._first_check(mock_deps)

        get_user.assert_awaited_once_with(USER_ID)
        state_for.assert_awaited_once_with(USER_ID)

    @time_machine.travel(_MORNING)
    async def test_an_unknown_user_is_refused_by_name(self, mock_repo, mock_deps, watch):
        with patch(f"{_MOD}.user_repository.get", AsyncMock(return_value=None)):
            with pytest.raises(LookupError, match=USER_ID):
                await self._first_check(mock_deps)

    @time_machine.travel(_MORNING)
    async def test_a_todo_that_is_not_action_needed_keeps_its_own_check(
        self, mock_repo, mock_deps, watch, user_clock
    ):
        mock_deps.create.return_value = _todo_response()
        own = datetime(2026, 10, 15, 3, 30, tzinfo=UTC)

        await TrackedTodoService.create_tracked_todo(
            USER_ID,
            "Reply",
            labels=["needs-reply"],
            external_ref=_THREAD,
            schedule=TodoUpdate(scheduled_at=own),
        )

        assert mock_deps.create.await_args.args[0].scheduled_at == own


class TestCreateThreadTodo:
    """A todo about a Gmail thread is created already watching that thread both ways."""

    async def test_the_ref_reaches_the_insert(self, mock_repo, mock_deps, watch):
        mock_deps.create.return_value = _todo_response()
        await TrackedTodoService.create_tracked_todo(USER_ID, "Reply", external_ref=_THREAD)
        assert mock_deps.create.await_args.args[1] == USER_ID
        assert mock_deps.create.await_args.kwargs["external_ref"] == _THREAD

    async def test_incoming_and_sent_mail_on_the_thread_both_run_the_todo(
        self, mock_repo, mock_deps, watch
    ):
        mock_deps.create.return_value = _todo_response()

        await TrackedTodoService.create_tracked_todo(USER_ID, "Reply", external_ref=_THREAD)

        calls = [c.kwargs for c in watch.register.await_args_list]
        assert sorted(c["trigger_name"] for c in calls) == sorted(
            [GMAIL_NEW_MESSAGE_TRIGGER_NAME, GMAIL_EMAIL_SENT_TRIGGER_NAME]
        )
        on_thread = [
            SubscriptionCondition(
                field_name="thread_id", operator=ConditionOperator.EQUALS, value="thread-1"
            )
        ]
        for kwargs in calls:
            assert kwargs["todo_id"] == TODO_ID
            assert kwargs["user_id"] == USER_ID
            assert kwargs["conditions"] == on_thread
            assert kwargs["action"] is SubscriptionAction.EXECUTE

    async def test_the_watches_follow_the_creation_entry(self, mock_repo, mock_deps, watch):
        """Each watch appends to activity.md, so it must land after the write that sets it."""
        order: list[str] = []
        mock_deps.create.return_value = _todo_response()
        mock_repo.update.side_effect = lambda *a, **k: order.append("setup")

        async def register(
            *, trigger_name: str, conditions: list[SubscriptionCondition], **_: object
        ) -> tuple[TriggerSubscription, None, bool]:
            order.append(trigger_name)
            return await _registered(trigger_name=trigger_name, conditions=conditions)

        watch.register.side_effect = register

        await TrackedTodoService.create_tracked_todo(USER_ID, "Reply", external_ref=_THREAD)

        assert order[0] == "setup" and len(order) == 3

    async def test_a_todo_without_a_ref_watches_nothing(self, mock_repo, mock_deps, watch):
        mock_deps.create.return_value = _todo_response()
        await TrackedTodoService.create_tracked_todo(USER_ID, "Reply")
        watch.register.assert_not_awaited()

    async def test_a_new_inbox_desk_runs_on_its_schedule_and_watches_no_mail(
        self, mock_repo: MagicMock, mock_deps: MagicMock, watch: SimpleNamespace
    ) -> None:
        desk = ExternalRef(source=ExternalRefSource.INBOX_DESK, id="gmail")
        mock_deps.create.return_value = _todo_response()

        await TrackedTodoService.create_tracked_todo(USER_ID, "Inbox desk", external_ref=desk)

        assert mock_deps.create.await_args.kwargs["external_ref"] == desk
        watch.register.assert_not_awaited()

    async def test_a_watch_that_fails_takes_the_todo_with_it(self, mock_repo, mock_deps, watch):
        """An unwatched thread todo would hold the thread's key, so every retry would get it back."""
        mock_deps.create.return_value = _todo_response()
        first = await _registered(trigger_name=GMAIL_NEW_MESSAGE_TRIGGER_NAME, conditions=[])
        watch.register.side_effect = [first, SubscriptionError("could not register")]

        with pytest.raises(SubscriptionError):
            await TrackedTodoService.create_tracked_todo(USER_ID, "Reply", external_ref=_THREAD)

        watch.unregister.assert_awaited_once_with(TODO_ID, USER_ID, first[0].id)
        watch.delete.assert_awaited_once_with(TODO_ID, USER_ID)

    async def test_a_rollback_that_fails_names_the_todo_it_kept(self, mock_repo, mock_deps, watch):
        """The caller has to act on the kept todo, so the error carries its id."""
        mock_deps.create.return_value = _todo_response()
        watch.register.side_effect = SubscriptionError("could not register")
        watch.delete.side_effect = RuntimeError("mongo down")

        with (
            patch(f"{_MOD}.log") as log_mock,
            pytest.raises(todo_errors.UnwatchedTodoKeptError) as raised,
        ):
            await TrackedTodoService.create_tracked_todo(USER_ID, "Reply", external_ref=_THREAD)

        assert raised.value.todo_id == TODO_ID
        assert (raised.value.status_code, raised.value.code, raised.value.public) == (
            HTTPStatus.INTERNAL_SERVER_ERROR,
            "unwatched_todo_kept",
            {"todo_id": TODO_ID},
        )
        assert raised.value.message == (
            f"Todo {TODO_ID} could not watch its thread (could not register) and could not be "
            "removed, so it is kept without its watch."
        )
        assert isinstance(raised.value.__cause__, RuntimeError)
        log_mock.error.assert_called_once_with(
            "tracked_todo.unwatched_discard_failed",
            todo_id=TODO_ID,
            user_id=USER_ID,
            error="mongo down",
            error_type="RuntimeError",
        )


_NEXT_CHECK = datetime(2026, 11, 12, 9, 0, tzinfo=UTC)
_REOPENED_ID = "66f838cc8829054e5f10e40b"


def _closed_thread_todo(**overrides: object) -> TodoDocument:
    fields: dict[str, object] = {
        "id": _REOPENED_ID,
        "completed": True,
        "completed_at": datetime(2026, 11, 1, tzinfo=UTC),
        "external_ref": _THREAD,
        "canvas_content": starting_canvas("Reply to Sam", ["Draft, never send."]),
    }
    fields.update(overrides)
    return _todo_doc(**fields)


class TestACreateForACompletedRefReopensIt:
    """A create whose ref's newest todo is completed reopens that todo instead of inserting."""

    @pytest.fixture
    def reopen(self, mock_repo, mock_deps):
        mock_repo.find_latest_by_external_ref = AsyncMock(return_value=_closed_thread_todo())
        with patch.object(
            TrackedTodoService, "_reopen_for_its_ref", new_callable=AsyncMock
        ) as reopen:
            reopen.return_value = _todo_response(title="Sam wrote back")
            yield reopen

    async def test_a_create_that_may_not_reopen_reports_the_completed_todo(
        self, mock_repo, mock_deps
    ) -> None:
        """The caller needs the todo it collided with — that is what it shows the model."""
        done = _closed_thread_todo()
        mock_repo.find_latest_by_external_ref = AsyncMock(return_value=done)

        with pytest.raises(ExternalRefTakenError) as taken:
            await TrackedTodoService.create_tracked_todo(
                USER_ID, "Learn the user", external_ref=_THREAD, reopen_completed=False
            )

        assert taken.value.existing is done

    async def test_it_reopens_the_refs_completed_todo_as_the_create(
        self, mock_repo, mock_deps, reopen
    ):
        result = await TrackedTodoService.create_tracked_todo(
            USER_ID,
            "Sam wrote back",
            labels=["needs-reply"],
            delivery=WorkflowDelivery.SILENT,
            source_conversation_id="abcdef1234567890",
            external_ref=_THREAD,
            schedule=TodoUpdate(waiting_on=WaitingOn.EVENT, scheduled_at=_NEXT_CHECK),
            done_when=["Sam has the lease"],
            evidence="his reply on the thread",
        )

        assert result.todo is reopen.return_value and result.reopened is True
        mock_repo.find_latest_by_external_ref.assert_awaited_once_with(USER_ID, _THREAD)
        mock_deps.create.assert_not_awaited()
        (previous, update, schedule), kwargs = reopen.await_args
        assert previous is mock_repo.find_latest_by_external_ref.return_value
        assert kwargs == {
            "done_when": ["Sam has the lease"],
            "evidence": "his reply on the thread",
            "actor": "GAIA in conversation abcdef12",
        }
        assert schedule.scheduled_at == _NEXT_CHECK and schedule.waiting_on is WaitingOn.EVENT
        assert update.model_fields_set == {
            *REOPEN_CLEARED_SCHEDULE_FIELDS,
            *REOPEN_RESET_COUNTERS,
            *schedule.model_fields_set,
            "title",
            "labels",
            "delivery",
            "reads_only_from_apps",
            "parent_todo_id",
        }
        assert update.title == "Sam wrote back"
        assert update.labels == ["needs-reply", GAIA_TRACKED_LABEL]
        assert update.delivery is WorkflowDelivery.SILENT
        assert update.parent_todo_id is None
        assert update.scheduled_at == _NEXT_CHECK and update.waiting_on is WaitingOn.EVENT
        assert update.recurrence is None and update.due_date is None
        assert update.expires_at is None
        # A create that does not ask for it leaves the ref's todo writable, as a new one would.
        assert update.reads_only_from_apps is False
        # A reopen is a fresh start: no retries carried from before.
        assert update.gaia_retry_count == 0

    async def test_a_read_only_create_reopens_the_refs_todo_under_the_same_restriction(
        self, mock_repo, mock_deps, reopen
    ) -> None:
        await TrackedTodoService.create_tracked_todo(
            USER_ID, "Learn the user", external_ref=_THREAD, reads_only_from_apps=True
        )

        update = reopen.await_args.args[1]
        assert update.reads_only_from_apps is True

    async def test_project_description_references_and_priority_apply_only_when_given(
        self, mock_repo, mock_deps, reopen
    ):
        schedule = TodoUpdate(waiting_on=WaitingOn.EVENT, scheduled_at=_NEXT_CHECK)
        with patch(f"{_MOD}.require_project", new_callable=AsyncMock) as require_project:
            await TrackedTodoService.create_tracked_todo(
                USER_ID, "Reply", external_ref=_THREAD, schedule=schedule
            )
            bare = reopen.await_args.args[1]
            require_project.assert_not_awaited()

            await TrackedTodoService.create_tracked_todo(
                USER_ID,
                "Reply",
                project_id="66f838cc8829054e5f10e40a",
                description="the lease thread",
                references=["66f838cc8829054e5f10e409"],
                priority=Priority.HIGH,
                external_ref=_THREAD,
                schedule=schedule,
            )
        given = reopen.await_args.args[1]

        assert {"project_id", "description", "references", "priority"}.isdisjoint(
            bare.model_fields_set
        )
        require_project.assert_awaited_once_with(USER_ID, "66f838cc8829054e5f10e40a")
        assert given.project_id == "66f838cc8829054e5f10e40a"
        assert given.description == "the lease thread"
        assert given.references == ["66f838cc8829054e5f10e409"]
        assert given.priority is Priority.HIGH

    async def test_a_project_the_user_does_not_have_reopens_nothing(
        self, mock_repo, mock_deps, reopen
    ):
        with (
            patch(
                f"{_MOD}.require_project",
                new_callable=AsyncMock,
                side_effect=ValueError("Project 66f838cc8829054e5f10e40a not found"),
            ),
            pytest.raises(ValueError, match="not found"),
        ):
            await TrackedTodoService.create_tracked_todo(
                USER_ID,
                "Reply",
                project_id="66f838cc8829054e5f10e40a",
                external_ref=_THREAD,
                schedule=TodoUpdate(waiting_on=WaitingOn.EVENT, scheduled_at=_NEXT_CHECK),
            )

        reopen.assert_not_awaited()

    async def test_a_sub_todo_create_reopens_under_its_parent_by_gaia(
        self, mock_repo, mock_deps, reopen
    ):
        mock_repo.get.return_value = _parent()

        await TrackedTodoService.create_tracked_todo(
            USER_ID,
            "Reply",
            parent_todo_id=_PARENT_ID,
            external_ref=_THREAD,
            schedule=TodoUpdate(waiting_on=WaitingOn.EVENT, scheduled_at=_NEXT_CHECK),
        )

        assert reopen.await_args.args[1].parent_todo_id == _PARENT_ID
        assert reopen.await_args.kwargs["actor"] == "GAIA"

    async def test_an_open_newest_todo_leaves_the_insert_to_refuse_the_create(
        self, mock_repo, mock_deps, reopen
    ):
        mock_repo.find_latest_by_external_ref.return_value = _closed_thread_todo(completed=False)
        mock_deps.create.return_value = _todo_response()

        with patch(f"{_MOD}.watch_external_ref", new_callable=AsyncMock):
            result = await TrackedTodoService.create_tracked_todo(
                USER_ID, "Reply", external_ref=_THREAD
            )

        reopen.assert_not_awaited()
        mock_deps.create.assert_awaited_once()
        assert result.reopened is False

    async def test_a_create_without_a_ref_never_looks_for_one(self, mock_repo, mock_deps, reopen):
        mock_deps.create.return_value = _todo_response()

        await TrackedTodoService.create_tracked_todo(USER_ID, "Reply")

        mock_repo.find_latest_by_external_ref.assert_not_awaited()
        reopen.assert_not_awaited()


@asynccontextmanager
async def _reopening(*_args: object, **_kwargs: object) -> AsyncIterator[None]:
    yield


class TestReopenForItsRef:
    """The reopen keeps the todo's history and applies the create on top of it."""

    @pytest.fixture
    def seams(self, mock_repo):
        reopened = _closed_thread_todo(completed=False, completed_at=None)
        mock_repo.get = AsyncMock(return_value=reopened)
        mock_repo.update_if_completed = AsyncMock(return_value=reopened)
        with (
            patch(f"{_MOD}.reopening_todos", side_effect=_reopening) as m_reopening,
            patch(f"{_MOD}.record_field_changes", new_callable=AsyncMock) as m_fields,
            patch(f"{_MOD}.record_waiting_change", new_callable=AsyncMock) as m_waiting,
            patch(f"{_MOD}.update_canvas_embedding", new_callable=AsyncMock) as m_index,
            patch(f"{_MOD}.capture") as m_capture,
            patch(f"{_MOD}._reconcile_parent_completion", new_callable=AsyncMock) as m_reconcile,
            patch(
                f"{_MOD}.todo_responses",
                new_callable=AsyncMock,
                return_value=[_todo_response()],
            ) as m_responses,
        ):
            yield SimpleNamespace(
                doc=reopened,
                reopening=m_reopening,
                fields=m_fields,
                waiting=m_waiting,
                index=m_index,
                capture=m_capture,
                reconcile=m_reconcile,
                responses=m_responses,
            )

    @staticmethod
    async def _reopen(
        done_when: Sequence[str] = ("Sam has the lease",), evidence: str = "his reply"
    ) -> TodoResponse:
        return await TrackedTodoService._reopen_for_its_ref(
            _closed_thread_todo(),
            TodoUpdate(title="Sam wrote back"),
            TodoUpdate(scheduled_at=_NEXT_CHECK),
            done_when=done_when,
            evidence=evidence,
            actor="GAIA",
        )

    async def test_it_writes_the_create_on_top_of_the_kept_canvas_and_opens_it(
        self, mock_repo, seams
    ):
        response = await self._reopen()

        assert response == seams.responses.return_value[0]
        args, kwargs = mock_repo.update_if_completed.await_args
        assert args == (_REOPENED_ID, USER_ID)
        update: TodoUpdate = kwargs["update"]
        # Only what the create set is written: an unset field keeps the todo's own value.
        assert update.model_fields_set == {"title", "canvas_content", "completed", "completed_at"}
        assert update.title == "Sam wrote back"
        assert update.completed is False and update.completed_at is None
        mock_repo.get.assert_awaited_once_with(_REOPENED_ID, user_id=USER_ID)
        seams.responses.assert_awaited_once_with(USER_ID, [seams.doc])
        assert update.canvas_content is not None
        assert update.canvas_content.startswith("# Reply to Sam\n")
        assert "- Draft, never send." in update.canvas_content
        assert section_body(update.canvas_content, CANVAS_DONE_WHEN_SECTION) == (
            "- Sam has the lease"
        )
        assert section_body(update.canvas_content, CANVAS_EVIDENCE_SECTION) == "his reply"
        seams.reopening.assert_called_once_with(
            USER_ID, [_REOPENED_ID], reopening=True, detail="by GAIA"
        )

    async def test_it_logs_the_schedule_reindexes_and_reports_the_reopen(self, seams):
        await self._reopen()

        seams.fields.assert_awaited_once_with(
            _REOPENED_ID, USER_ID, TodoUpdate(scheduled_at=_NEXT_CHECK), by="GAIA"
        )
        seams.waiting.assert_awaited_once_with(
            _REOPENED_ID, USER_ID, TodoUpdate(scheduled_at=_NEXT_CHECK), by="GAIA"
        )
        row = seams.index.await_args.args[0]
        assert row.todo_id == _REOPENED_ID and row.user_id == USER_ID
        assert row.title == seams.doc.title
        assert row.text.startswith(seams.doc.canvas_content or "")
        (user, event), _ = seams.capture.call_args
        assert user == UserId(USER_ID)
        assert event.todo_id == _REOPENED_ID and event.ref_source == ExternalRefSource.GMAIL_THREAD
        seams.reconcile.assert_not_awaited()

    async def test_a_todo_without_a_canvas_reopens_onto_the_template_under_its_own_title(
        self, mock_repo, seams
    ):
        await TrackedTodoService._reopen_for_its_ref(
            _closed_thread_todo(canvas_content=None),
            TodoUpdate(title="Sam wrote back"),
            TodoUpdate(scheduled_at=_NEXT_CHECK),
            done_when=(),
            evidence=None,
            actor="GAIA",
        )

        update: TodoUpdate = mock_repo.update_if_completed.await_args.kwargs["update"]
        assert update.canvas_content == CANVAS_TEMPLATE.format(title=_todo_doc().title)

    async def test_a_reopened_sub_todo_is_reconciled_against_its_parent(self, mock_repo, seams):
        mock_repo.get.return_value = seams.doc.model_copy(update={"parent_todo_id": _PARENT_ID})

        await self._reopen()

        seams.reconcile.assert_awaited_once_with(USER_ID, _PARENT_ID, _REOPENED_ID)

    async def test_a_ref_another_create_took_meanwhile_is_a_named_conflict(self, mock_repo, seams):
        holder = _todo_doc(id="66f838cc8829054e5f10e40a", title="Reply to Sam")
        mock_repo.update_if_completed.side_effect = AlreadyExistsError("E11000")
        mock_repo.find_open_by_external_ref = AsyncMock(return_value=holder)

        with (
            patch(
                "app.services.todos.todo_service.todo_repository.find_open_by_external_ref",
                new=mock_repo.find_open_by_external_ref,
            ),
            pytest.raises(ExternalRefTakenError) as taken,
        ):
            await self._reopen()

        assert taken.value.existing is holder
        assert isinstance(taken.value.__cause__, AlreadyExistsError)
        mock_repo.find_open_by_external_ref.assert_awaited_once_with(USER_ID, _THREAD)
        seams.fields.assert_not_awaited()

    async def test_a_canvas_that_breaks_the_shape_is_refused_before_any_write(
        self, mock_repo, seams
    ):
        with pytest.raises(CanvasShapeError):
            await self._reopen(done_when=[], evidence="## Activity Log\n- smuggled in")

        mock_repo.update_if_completed.assert_not_awaited()

    async def test_a_todo_vanished_after_the_write_fails_loud(self, mock_repo, seams):
        mock_repo.get.return_value = None

        with pytest.raises(LookupError, match=f"Todo {_REOPENED_ID} vanished"):
            await self._reopen()

    async def test_a_todo_without_a_ref_has_nothing_to_reopen_for(self, mock_repo, seams):
        with pytest.raises(ValueError, match=f"Todo {TODO_ID} has no outside object"):
            await TrackedTodoService._reopen_for_its_ref(
                _todo_doc(completed=True),
                TodoUpdate(),
                TodoUpdate(),
                done_when=(),
                evidence=None,
                actor="GAIA",
            )

        mock_repo.update_if_completed.assert_not_awaited()

    async def test_a_todo_another_create_reopened_first_is_a_named_conflict(self, mock_repo, seams):
        holder = _closed_thread_todo(completed=False, completed_at=None)
        mock_repo.update_if_completed.return_value = None
        mock_repo.find_open_by_external_ref = AsyncMock(return_value=holder)

        with pytest.raises(ExternalRefTakenError) as taken:
            await self._reopen()

        assert taken.value.existing is holder
        mock_repo.find_open_by_external_ref.assert_awaited_once_with(USER_ID, _THREAD)
        seams.fields.assert_not_awaited()
        seams.waiting.assert_not_awaited()
        seams.index.assert_not_awaited()
        seams.capture.assert_not_called()

    async def test_a_todo_neither_completed_nor_open_fails_loud(self, mock_repo, seams):
        mock_repo.update_if_completed.return_value = None
        mock_repo.find_open_by_external_ref = AsyncMock(return_value=None)

        with pytest.raises(
            LookupError, match=f"Todo {_REOPENED_ID} was neither completed nor open to reopen"
        ):
            await self._reopen()

        seams.fields.assert_not_awaited()

    async def test_a_legacy_activity_section_moves_into_activity_md_ahead_of_its_log(
        self, mock_repo, seams
    ):
        legacy = (
            "# Reply to Sam\n\n## Current State\nWaiting.\n\n"
            "## Activity Log\n- 2026-09-12: drafted a reply\n\n## Learnings\n"
        )

        await TrackedTodoService._reopen_for_its_ref(
            _closed_thread_todo(
                canvas_content=legacy, activity_content="- 2026-11-01 [completed] Sam replied"
            ),
            TodoUpdate(title="Sam wrote back"),
            TodoUpdate(scheduled_at=_NEXT_CHECK),
            done_when=(),
            evidence=None,
            actor="GAIA",
        )

        update: TodoUpdate = mock_repo.update_if_completed.await_args.kwargs["update"]
        assert update.canvas_content is not None
        assert "## Activity Log" not in update.canvas_content
        assert section_body(update.canvas_content, CANVAS_CURRENT_STATE_SECTION) == "Waiting."
        assert update.activity_content == (
            "- 2026-09-12: drafted a reply\n\n- 2026-11-01 [completed] Sam replied"
        )

    async def test_a_canvas_with_nothing_to_move_leaves_activity_md_alone(self, mock_repo, seams):
        await self._reopen()

        update: TodoUpdate = mock_repo.update_if_completed.await_args.kwargs["update"]
        assert "activity_content" not in update.model_fields_set


class TestCreateTrackedTodo:
    async def test_activity_in_the_initial_canvas_is_moved_to_activity_md(
        self, mock_repo, mock_deps
    ):
        """Seen with a real model: it still composes an Activity Log section inside initial_canvas; the split at create time keeps canvas.md a recall doc without waiting for the sweep."""
        mock_deps.create.return_value = _todo_response()
        initial = (
            "# T\n\n## Key Details\n- Thread: NW-4471\n\n## Current State\nWaiting.\n\n"
            "## Activity Log\n- 2026-09-12: Tracked todo created.\n\n## Learnings\n"
        )

        await TrackedTodoService.create_tracked_todo(
            USER_ID, "Prepare Q3 report", initial_canvas=initial
        )

        update = mock_repo.update.await_args.kwargs["update"]
        assert "## Activity Log" not in update.canvas_content
        assert "- Thread: NW-4471" in update.canvas_content
        assert update.activity_content.startswith("- 2026-09-12: Tracked todo created.")
        assert update.activity_content.endswith("[created]")
        assert "Tracked todo created" in mock_deps.store.await_args.args[0].text

    async def test_activity_and_embedding_are_joined_with_a_blank_line(self, mock_repo, mock_deps):
        """The moved activity, creation marker, and embedding text are separate paragraphs joined by a blank line; any other joiner welds them into one line the append-only parser can no longer read."""
        mock_deps.create.return_value = _todo_response()
        fixed = datetime(2026, 9, 13, 12, 0, tzinfo=UTC)
        initial = "# T\n\n## Activity Log\n- did x\n\n## Learnings\n"

        with (
            patch("app.services.todo_activity.datetime") as m_dt,
            patch(f"{_MOD}.datetime") as m_now,
        ):
            m_dt.now.return_value = fixed
            m_now.now.return_value = fixed
            await TrackedTodoService.create_tracked_todo(
                USER_ID, "Prepare Q3 report", initial_canvas=initial
            )

        update = mock_repo.update.await_args.kwargs["update"]
        assert update.activity_content == "- did x\n\n- 2026-09-13T12:00:00+00:00 [created]"
        assert mock_deps.store.await_args.args[0].text == (
            f"{update.canvas_content}\n\n- did x\n\n- 2026-09-13T12:00:00+00:00 [created]"
        )

    async def test_the_creation_entry_names_its_conversation_at_the_creation_time(
        self, mock_repo, mock_deps
    ):
        mock_deps.create.return_value = _todo_response()
        fixed = datetime(2026, 9, 13, 12, 0, tzinfo=UTC)

        with patch(f"{_MOD}.datetime") as m_now:
            m_now.now.return_value = fixed
            await TrackedTodoService.create_tracked_todo(
                USER_ID, "Prepare Q3 report", source_conversation_id="0123abcd-ffff-4444"
            )

        assert mock_repo.update.await_args.kwargs["update"].activity_content == (
            "- 2026-09-13T12:00:00+00:00 [created] from conversation 0123abcd"
        )

    async def test_the_schedule_is_saved_with_the_insert(self, mock_repo, mock_deps):
        """A schedule written after the insert could fail and leave the todo half-made for a retry to duplicate."""
        mock_deps.create.return_value = _todo_response()
        at = datetime(2026, 10, 3, 9, 0, tzinfo=UTC)
        due = datetime(2026, 10, 2, 17, 0, tzinfo=UTC)
        expires = datetime(2026, 10, 9, 0, 0, tzinfo=UTC)
        schedule = TodoUpdate(scheduled_at=at, recurrence="daily", due_date=due, expires_at=expires)

        await TrackedTodoService.create_tracked_todo(
            USER_ID, "Prepare Q3 report", schedule=schedule
        )

        inserted: TodoModel = mock_deps.create.call_args.args[0]
        assert (inserted.scheduled_at, inserted.recurrence) == (at, "daily")
        assert (inserted.due_date, inserted.expires_at) == (due, expires)
        assert mock_repo.update.await_args.kwargs["update"].model_fields_set.isdisjoint(
            {"scheduled_at", "recurrence", "due_date", "expires_at"}
        )

    async def test_the_apps_read_only_flag_is_saved_with_the_insert(
        self, mock_repo, mock_deps
    ) -> None:
        """A flag written after the insert would leave the todo writable to apps when that write failed."""
        mock_deps.create.return_value = _todo_response()

        await TrackedTodoService.create_tracked_todo(
            USER_ID, "Prepare Q3 report", reads_only_from_apps=True
        )

        inserted: TodoModel = mock_deps.create.call_args.args[0]
        assert inserted.reads_only_from_apps is True
        update = mock_repo.update.await_args.kwargs["update"]
        assert "reads_only_from_apps" not in update.model_fields_set

    @pytest.mark.parametrize(
        ("conversation_id", "actor"),
        [("00f7c88f-4ac1-4169", "GAIA in conversation 00f7c88f"), (None, "GAIA")],
        ids=["from-a-conversation", "outside-a-conversation"],
    )
    async def test_the_schedule_is_on_the_timeline_naming_who_set_it(
        self, mock_repo, mock_deps, conversation_id, actor
    ):
        mock_deps.create.return_value = _todo_response()
        fixed = datetime(2026, 9, 13, 12, 0, tzinfo=UTC)
        due = datetime(2026, 10, 2, 17, 0, tzinfo=UTC)

        with patch(f"{_MOD}.datetime") as m_now:
            m_now.now.return_value = fixed
            await TrackedTodoService.create_tracked_todo(
                USER_ID,
                "Prepare Q3 report",
                source_conversation_id=conversation_id,
                schedule=TodoUpdate(due_date=due),
            )

        activity = mock_repo.update.await_args.kwargs["update"].activity_content
        assert activity.splitlines()[-1] == (
            f"- 2026-09-13T12:00:00+00:00 [due_date_changed] due {due.isoformat()}, by {actor}"
        )
        assert activity.count("\n") == 1  # the creation marker, then the due date

    async def test_an_initial_canvas_missing_sections_gets_them(self, mock_repo, mock_deps):
        """A canvas a later edit would refuse for its shape must not be created in that shape."""
        mock_deps.create.return_value = _todo_response()

        await TrackedTodoService.create_tracked_todo(
            USER_ID, "Prepare Q3 report", initial_canvas="# T\n\n## Key Details\nk\n"
        )

        canvas = mock_repo.update.await_args.kwargs["update"].canvas_content
        for section in ("## Current State", "## Context", "## Learnings"):
            assert canvas.count(section) == 1

    async def test_done_when_and_evidence_land_in_their_canvas_sections(self, mock_repo, mock_deps):
        """Every run reads what closes the todo and where the proof will show up."""
        mock_deps.create.return_value = _todo_response()

        await TrackedTodoService.create_tracked_todo(
            USER_ID,
            "Hidden per-todo chat",
            done_when=["the feature is live for users", " ", "the changelog names it"],
            evidence="the release notes on the changelog page",
        )

        canvas = mock_repo.update.await_args.kwargs["update"].canvas_content
        assert section_body(canvas, CANVAS_DONE_WHEN_SECTION) == (
            "- the feature is live for users\n- the changelog names it"
        )
        assert section_body(canvas, CANVAS_EVIDENCE_SECTION) == (
            "the release notes on the changelog page"
        )

    async def test_the_next_step_rule_judges_the_todo_as_it_will_be_created(
        self, mock_repo, mock_deps
    ):
        mock_deps.create.return_value = _todo_response()
        at = datetime.now(UTC) + timedelta(days=1)

        await TrackedTodoService.create_tracked_todo(
            USER_ID,
            "Prepare Q3 report",
            labels=["work"],
            schedule=TodoUpdate(waiting_on=WaitingOn.TIME, scheduled_at=at),
        )

        checked: TodoDocument = mock_deps.open_state.call_args.args[0]
        assert (checked.user_id, checked.title) == (USER_ID, "Prepare Q3 report")
        assert checked.labels == ["work", GAIA_TRACKED_LABEL]
        assert (checked.waiting_on, checked.scheduled_at) == (WaitingOn.TIME, at)

    async def test_a_clean_initial_canvas_sets_no_activity(self, mock_repo, mock_deps):
        mock_deps.create.return_value = _todo_response()

        await TrackedTodoService.create_tracked_todo(
            USER_ID, "Prepare Q3 report", initial_canvas="# T\n\n## Key Details\nk\n"
        )

        update = mock_repo.update.await_args.kwargs["update"]
        assert update.canvas_content.startswith(
            "# T\n\n## Standing rules\n\n## Done when\n\n## Evidence\n\n## Key Details\nk\n"
        )
        assert update.activity_content.count("\n") == 0  # only the creation marker

    async def test_creates_with_template_canvas_and_indexes(self, mock_repo, mock_deps):
        mock_deps.create.return_value = _todo_response()

        result = await TrackedTodoService.create_tracked_todo(USER_ID, "Prepare Q3 report")

        assert result.todo.id == TODO_ID and result.reopened is False
        assert result.todo.vfs_path == f"/workspace/gaia-tasks/{TODO_ID}"

        todo_model: TodoModel = mock_deps.create.call_args.args[0]
        assert GAIA_TRACKED_LABEL in todo_model.labels

        update = mock_repo.update.await_args.kwargs["update"]
        assert update.vfs_path == f"/workspace/gaia-tasks/{TODO_ID}"
        assert update.canvas_content == CANVAS_TEMPLATE.format(title="Prepare Q3 report")
        # Lifecycle lives in activity.md; log.md is only the audit of file writes.
        assert update.log_content == "# System Log: Prepare Q3 report\n"
        # activity.md is never empty: an `edit` that appends needs a last line
        # to anchor on, and a real model tried exactly that on a fresh todo.
        assert update.activity_content is not None
        assert update.activity_content.startswith("- 20")
        assert update.activity_content.endswith("[created]")

        mock_deps.store.assert_awaited_once()
        row = mock_deps.store.call_args.args[0]
        assert (row.todo_id, row.user_id, row.title) == (TODO_ID, USER_ID, "Prepare Q3 report")
        mock_deps.sync.assert_called_once_with(USER_ID)

    async def test_a_new_todo_is_inserted_with_the_description_project_and_priority_given(
        self, mock_repo, mock_deps
    ):
        mock_deps.create.return_value = _todo_response()

        await TrackedTodoService.create_tracked_todo(
            USER_ID,
            "Prepare Q3 report",
            description="numbers for the board",
            project_id="66f838cc8829054e5f10e40c",
            priority=Priority.HIGH,
        )

        todo_model: TodoModel = mock_deps.create.call_args.args[0]
        assert todo_model.description == "numbers for the board"
        assert todo_model.project_id == "66f838cc8829054e5f10e40c"
        assert todo_model.priority is Priority.HIGH

    async def test_uses_provided_initial_canvas(self, mock_repo, mock_deps):
        mock_deps.create.return_value = _todo_response()

        await TrackedTodoService.create_tracked_todo(
            USER_ID, "Prepare Q3 report", initial_canvas="custom canvas"
        )

        assert mock_repo.update.await_args.kwargs["update"].canvas_content.startswith(
            "custom canvas"
        )
        assert mock_deps.store.call_args.args[0].text.startswith("custom canvas")

    async def test_run_results_are_delivered_unless_the_caller_opts_out(self, mock_repo, mock_deps):
        """The default decides whether a new tracked todo ever messages the user at all."""
        mock_deps.create.return_value = _todo_response()

        await TrackedTodoService.create_tracked_todo(USER_ID, "Prepare Q3 report")

        assert mock_deps.create.call_args.args[0].delivery is WorkflowDelivery.NOW

    async def test_a_caller_can_create_a_silent_todo(self, mock_repo, mock_deps):
        mock_deps.create.return_value = _todo_response()

        await TrackedTodoService.create_tracked_todo(
            USER_ID, "Prepare Q3 report", delivery=WorkflowDelivery.SILENT
        )

        assert mock_deps.create.call_args.args[0].delivery is WorkflowDelivery.SILENT

    async def test_preserves_caller_labels(self, mock_repo, mock_deps):
        mock_deps.create.return_value = _todo_response()

        await TrackedTodoService.create_tracked_todo(
            USER_ID, "Prepare Q3 report", labels=["work", "finance"]
        )

        todo_model: TodoModel = mock_deps.create.call_args.args[0]
        assert set(todo_model.labels) == {"work", "finance", GAIA_TRACKED_LABEL}

    async def test_the_todos_it_references_are_saved_with_it(self, mock_repo, mock_deps):
        mock_deps.create.return_value = _todo_response()

        await TrackedTodoService.create_tracked_todo(
            USER_ID, "Reply to Sam", references=["desk-1", "lease-1"]
        )

        assert mock_deps.create.call_args.args[0].references == ["desk-1", "lease-1"]

    async def test_standing_rules_over_their_cap_save_nothing(self, mock_repo, mock_deps):
        rules = "- " + "x" * todo_constants.STANDING_RULES_MAX_CHARS

        with pytest.raises(todo_errors.CanvasShapeError, match="shorten"):
            await TrackedTodoService.create_tracked_todo(
                USER_ID, "Inbox desk", initial_canvas=f"## Standing rules\n{rules}\n"
            )

        mock_deps.create.assert_not_awaited()
        mock_repo.update.assert_not_awaited()

    def test_a_canvas_refusal_is_a_bad_request_naming_every_problem(self) -> None:
        refused = todo_errors.CanvasShapeError(["shorten the rules", "merge the sections"])

        assert (refused.status_code, refused.code, refused.message) == (
            400,
            "canvas_shape_invalid",
            "initial_canvas breaks the canvas shape: shorten the rules; merge the sections.",
        )


_PARENT_ID = "66f838cc8829054e5f10e401"
_CHILD_ID = "66f838cc8829054e5f10e402"


def _parent(**overrides: object) -> TodoDocument:
    return _todo_doc(id=_PARENT_ID, title="Inbox desk", **overrides)


def _child(**overrides: object) -> TodoDocument:
    fields: dict[str, object] = {"id": _CHILD_ID, "title": "Reply to Sam"}
    fields.update(overrides)
    return _todo_doc(parent_todo_id=_PARENT_ID, **fields)


class TestSubTodoParent:
    """One level deep, same owner, open and tracked: anything else is refused before a write."""

    async def test_an_open_tracked_todo_of_the_same_user_is_accepted(self, mock_repo):
        mock_repo.get.return_value = _parent()

        await require_sub_todo_parent(USER_ID, _PARENT_ID)

        mock_repo.get.assert_awaited_once_with(_PARENT_ID, user_id=USER_ID)

    @pytest.mark.parametrize(
        ("parent", "reason"),
        [
            pytest.param(None, "no open tracked todo", id="missing-or-another-users"),
            pytest.param(_todo_doc(id=_PARENT_ID, completed=True), "is completed", id="completed"),
            pytest.param(
                _todo_doc(id=_PARENT_ID, labels=["work"]), "not a tracked todo", id="untracked"
            ),
            pytest.param(
                _todo_doc(id=_PARENT_ID, parent_todo_id=_CHILD_ID),
                "itself a sub-todo",
                id="grandchild",
            ),
        ],
    )
    async def test_an_unusable_parent_is_refused_with_the_reason(self, mock_repo, parent, reason):
        mock_repo.get.return_value = parent

        with pytest.raises(SubTodoParentError, match=reason):
            await require_sub_todo_parent(USER_ID, _PARENT_ID)

    async def test_a_todo_cannot_be_its_own_parent(self, mock_repo):
        mock_repo.get.return_value = _parent()

        with pytest.raises(SubTodoParentError) as refused:
            await require_sub_todo_parent(USER_ID, _PARENT_ID, child_id=_PARENT_ID)

        assert refused.value.message == "A todo cannot be its own parent."
        assert refused.value.status_code == HTTPStatus.BAD_REQUEST
        assert refused.value.code == "sub_todo_parent_invalid"

    async def test_a_todo_with_sub_todos_cannot_become_one(self, mock_repo):
        mock_repo.get.return_value = _parent()
        mock_repo.find_sub_todos.return_value = [_child()]

        with pytest.raises(SubTodoParentError, match="has sub-todos of its own"):
            await require_sub_todo_parent(USER_ID, _PARENT_ID, child_id=TODO_ID)

        mock_repo.find_sub_todos.assert_awaited_once_with(USER_ID, [TODO_ID])

    async def test_a_completed_todo_cannot_become_one(self, mock_repo):
        finished = _child().model_copy(update={"completed": True})
        mock_repo.get.side_effect = [_parent(), finished]

        with pytest.raises(SubTodoParentError) as refused:
            await require_sub_todo_parent(USER_ID, _PARENT_ID, child_id=TODO_ID)

        assert refused.value.message == (
            f"{TODO_ID} is completed; only an open todo can become a sub-todo."
        )
        mock_repo.find_sub_todos.assert_not_awaited()
        assert mock_repo.get.await_args_list[1] == call(TODO_ID, user_id=USER_ID)

    async def test_an_untracked_todo_cannot_become_one(self, mock_repo):
        plain = _child().model_copy(update={"labels": ["work"]})
        mock_repo.get.side_effect = [_parent(), plain]

        with pytest.raises(SubTodoParentError, match="not a tracked todo"):
            await require_sub_todo_parent(USER_ID, _PARENT_ID, child_id=TODO_ID)


class TestReconcileParentCompletion:
    """The link check and the write are two writes; a completion can run between them."""

    async def test_an_open_parent_keeps_the_newborn(self, mock_repo):
        mock_repo.get.return_value = _parent()
        with patch.object(
            TrackedTodoService, "complete_tracked_todo", new_callable=AsyncMock
        ) as complete:
            await _reconcile_parent_completion(USER_ID, _PARENT_ID, _CHILD_ID)

        complete.assert_not_awaited()

    async def test_a_parent_completed_mid_create_completes_the_newborn(self, mock_repo):
        mock_repo.get.return_value = _parent().model_copy(update={"completed": True})
        with patch.object(
            TrackedTodoService, "complete_tracked_todo", new_callable=AsyncMock
        ) as complete:
            await _reconcile_parent_completion(USER_ID, _PARENT_ID, _CHILD_ID)

        assert complete.await_args.args[:2] == (_CHILD_ID, USER_ID)
        assert (
            complete.await_args.kwargs["summary"]
            == "Parent completed while this sub-todo was being created."
        )
        assert complete.await_args.kwargs["by"] is TodoCompleter.SYSTEM

    async def test_a_parent_deleted_mid_create_completes_the_newborn(self, mock_repo):
        mock_repo.get.return_value = None
        with patch.object(
            TrackedTodoService, "complete_tracked_todo", new_callable=AsyncMock
        ) as complete:
            await _reconcile_parent_completion(USER_ID, _PARENT_ID, _CHILD_ID)

        complete.assert_awaited_once()
        assert (
            complete.await_args.kwargs["summary"]
            == "Parent completed while this sub-todo was being created."
        )


class TestCreateSubTodo:
    async def test_the_parent_reaches_the_insert(self, mock_repo, mock_deps):
        mock_repo.get.return_value = _parent()
        mock_deps.create.return_value = _todo_response()

        await TrackedTodoService.create_tracked_todo(
            USER_ID, "Reply to Sam", parent_todo_id=_PARENT_ID
        )

        assert mock_deps.create.await_args.kwargs["parent_todo_id"] == _PARENT_ID
        # Once to validate the parent before the insert, once to reconcile after it.
        assert mock_repo.get.await_args_list == [
            call(_PARENT_ID, user_id=USER_ID),
            call(_PARENT_ID, user_id=USER_ID),
        ]

    async def test_the_newborn_is_reconciled_against_the_parent_it_landed_under(
        self, mock_repo, mock_deps
    ):
        mock_repo.get.return_value = _parent()
        mock_deps.create.return_value = _todo_response()
        with patch(
            "app.services.tracked_todo_service._reconcile_parent_completion",
            new_callable=AsyncMock,
        ) as reconcile:
            await TrackedTodoService.create_tracked_todo(
                USER_ID, "Reply to Sam", parent_todo_id=_PARENT_ID
            )

        reconcile.assert_awaited_once_with(USER_ID, _PARENT_ID, TODO_ID)

    async def test_a_sub_todo_reports_to_its_parent_instead_of_the_user_by_default(
        self, mock_repo, mock_deps
    ):
        mock_repo.get.return_value = _parent()
        mock_deps.create.return_value = _todo_response()

        await TrackedTodoService.create_tracked_todo(
            USER_ID, "Reply to Sam", parent_todo_id=_PARENT_ID
        )

        assert mock_deps.create.call_args.args[0].delivery is WorkflowDelivery.SILENT

    @pytest.mark.regression
    async def test_a_thread_sub_todo_tells_the_user_itself_by_default(
        self, mock_repo, mock_deps, watch
    ):
        """Regression: the desk's thread todos were silent, so a reply that could not wait reached nobody."""
        mock_repo.get.return_value = _parent()
        mock_deps.create.return_value = _todo_response()

        await TrackedTodoService.create_tracked_todo(
            USER_ID, "Reply to Sam", parent_todo_id=_PARENT_ID, external_ref=_THREAD
        )

        assert mock_deps.create.call_args.args[0].delivery is WorkflowDelivery.NOW

    async def test_a_sub_todo_can_still_ask_to_message_the_user(self, mock_repo, mock_deps):
        mock_repo.get.return_value = _parent()
        mock_deps.create.return_value = _todo_response()

        await TrackedTodoService.create_tracked_todo(
            USER_ID, "Reply to Sam", parent_todo_id=_PARENT_ID, delivery=WorkflowDelivery.NOW
        )

        assert mock_deps.create.call_args.args[0].delivery is WorkflowDelivery.NOW

    async def test_an_unusable_parent_creates_nothing(self, mock_repo, mock_deps):
        with pytest.raises(SubTodoParentError):
            await TrackedTodoService.create_tracked_todo(
                USER_ID, "Reply to Sam", parent_todo_id=_PARENT_ID
            )

        mock_deps.create.assert_not_awaited()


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

        await TrackedTodoService.complete_tracked_todo(
            _PARENT_ID, USER_ID, "Desk retired", by=TodoCompleter.GAIA
        )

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
            'Parent "Inbox desk" completed: Desk retired',
        )
        assert mock_repo.find_sub_todos.await_args_list[0] == call(USER_ID, [_PARENT_ID])

    async def test_a_sub_todo_already_completed_is_left_alone(self, mock_repo, mock_deps):
        docs = {_PARENT_ID: _parent(), _CHILD_ID: _child(completed=True)}
        mock_repo.get.side_effect = lambda todo_id, user_id: docs.get(todo_id)
        mock_repo.find_sub_todos.return_value = [docs[_CHILD_ID]]

        await TrackedTodoService.complete_tracked_todo(
            _PARENT_ID, USER_ID, "Desk retired", by=TodoCompleter.GAIA
        )

        assert [c.args[0] for c in mock_repo.update.await_args_list] == [_PARENT_ID]

    async def test_a_sub_todo_created_while_the_parent_closes_is_completed_too(
        self, mock_repo, mock_deps
    ):
        docs = {_PARENT_ID: _parent(), _CHILD_ID: _child()}
        mock_repo.get.side_effect = lambda todo_id, user_id: docs.get(todo_id)
        mock_repo.find_sub_todos.side_effect = [[], [docs[_CHILD_ID]], [], []]

        await TrackedTodoService.complete_tracked_todo(
            _PARENT_ID, USER_ID, "Desk retired", by=TodoCompleter.GAIA
        )

        assert [c.args[0] for c in mock_repo.update.await_args_list] == [_PARENT_ID, _CHILD_ID]
        assert mock_repo.update.await_args_list[1].kwargs["update"].completed_by is (
            TodoCompleter.GAIA
        )
        assert mock_deps.record.await_args_list[1] == call(
            _CHILD_ID,
            USER_ID,
            TodoActivityEvent.COMPLETED,
            'Parent "Inbox desk" completed: Desk retired',
        )


class TestACompletedSubTodoReportsToItsParent:
    async def test_the_parents_timeline_gets_the_sub_todos_outcome(self, mock_repo, mock_deps):
        mock_repo.get.return_value = _child()

        await TrackedTodoService.complete_tracked_todo(
            _CHILD_ID, USER_ID, "Sam confirmed Friday", by=TodoCompleter.GAIA
        )

        assert mock_deps.record.await_args_list == [
            call(_CHILD_ID, USER_ID, TodoActivityEvent.COMPLETED, "Sam confirmed Friday"),
            call(
                _PARENT_ID,
                USER_ID,
                TodoActivityEvent.SUB_TODO_COMPLETED,
                f'"Reply to Sam" ({_CHILD_ID}): Sam confirmed Friday',
            ),
        ]

    async def test_a_top_level_todo_reports_nowhere(self, mock_repo, mock_deps):
        mock_repo.get.return_value = _parent()

        await TrackedTodoService.complete_tracked_todo(
            _PARENT_ID, USER_ID, "Desk retired", by=TodoCompleter.GAIA
        )

        assert mock_deps.record.await_args_list == [
            call(_PARENT_ID, USER_ID, TodoActivityEvent.COMPLETED, "Desk retired")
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
        with patch.object(TrackedTodoService, "schedule_execution", AsyncMock()) as armed:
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
            await TrackedTodoService.complete_tracked_todo(
                _CHILD_ID, USER_ID, "Sam confirmed", by=TodoCompleter.GAIA
            )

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

        await TrackedTodoService.complete_tracked_todo(
            _CHILD_ID, USER_ID, "Sam confirmed", by=TodoCompleter.GAIA
        )

        armed.assert_not_awaited()
        assert _PARENT_ID not in [c.args[0] for c in mock_repo.update.await_args_list]

    async def test_a_parent_already_due_sooner_is_not_pushed_later(
        self, mock_repo, mock_deps, parents, armed
    ):
        parents[_PARENT_ID] = _parent(
            waiting_on=WaitingOn.SUB_TODOS, scheduled_at=datetime.now(UTC) + timedelta(seconds=5)
        )

        await TrackedTodoService.complete_tracked_todo(
            _CHILD_ID, USER_ID, "Sam confirmed", by=TodoCompleter.GAIA
        )

        armed.assert_not_awaited()

    async def test_a_parent_due_exactly_at_the_wake_time_is_left_as_it_is(
        self, mock_repo, mock_deps, parents, armed
    ):
        frozen = datetime(2026, 11, 6, 9, 0, tzinfo=UTC)
        parents[_PARENT_ID] = _parent(
            waiting_on=WaitingOn.SUB_TODOS, scheduled_at=frozen + SUB_TODO_PARENT_WAKE_DELAY
        )

        with time_machine.travel(frozen, tick=False):
            await TrackedTodoService.complete_tracked_todo(
                _CHILD_ID, USER_ID, "Sam confirmed", by=TodoCompleter.GAIA
            )

        armed.assert_not_awaited()
        assert _PARENT_ID not in [c.args[0] for c in mock_repo.update.await_args_list]

    async def test_a_parent_that_is_already_closed_is_left_alone(
        self, mock_repo, mock_deps, parents, armed
    ):
        parents[_PARENT_ID] = _parent(waiting_on=WaitingOn.SUB_TODOS, completed=True)

        await TrackedTodoService.complete_tracked_todo(
            _CHILD_ID, USER_ID, "Sam confirmed", by=TodoCompleter.GAIA
        )

        armed.assert_not_awaited()


class TestTheSummaryCollapsesSubTodos:
    """Sub-todos would push every other todo out of the 15 the agent sees; they fold under a count."""

    async def test_only_top_level_todos_are_listed_each_with_its_open_sub_todo_count(
        self, mock_repo
    ):
        mock_repo.list_active_tracked.return_value = [_parent()]
        mock_repo.count_open_sub_todos.return_value = {_PARENT_ID: 12}

        summary = await TrackedTodoService.get_active_tracked_summary(USER_ID)

        mock_repo.list_active_tracked.assert_awaited_once_with(
            USER_ID, limit=ACTIVE_TRACKED_SUMMARY_LIMIT, top_level=True
        )
        mock_repo.count_open_sub_todos.assert_awaited_once_with(USER_ID, [_PARENT_ID])
        assert f"ID: {_PARENT_ID}" in summary
        assert "12 open sub-todos" in summary

    async def test_the_running_sub_todo_is_shown_even_though_sub_todos_are_folded(self, mock_repo):
        mock_repo.list_active_tracked.return_value = [_parent()]
        mock_repo.count_open_sub_todos.return_value = {_PARENT_ID: 1}
        mock_repo.get.return_value = _child()

        summary = await TrackedTodoService.get_active_tracked_summary(
            USER_ID, active_todo_id=_CHILD_ID
        )

        lines = summary.split("\n")
        assert lines[1].startswith('  ⭐ ACTIVE "Reply to Sam"')
        assert f"sub-todo of {_PARENT_ID}" in lines[1]
        mock_repo.get.assert_awaited_once_with(_CHILD_ID, user_id=USER_ID)

    async def test_a_todo_without_sub_todos_shows_no_count(self, mock_repo):
        doc = _todo_doc(
            waiting_on=WaitingOn.TIME, scheduled_at=datetime.now(UTC) + timedelta(days=3, hours=1)
        )
        mock_repo.list_active_tracked.return_value = [doc]

        summary = await TrackedTodoService.get_active_tracked_summary(USER_ID)

        assert "sub-todo" not in summary
        assert summary.split("\n")[1] == (
            '  "Prepare Q3 report" [work] (2d old, updated 0d ago)'
            " | next check in 3d"
            " | ID: todo-1 | files: /workspace/gaia-tasks/prepare-q3-report-todo-1/"
        )

    async def test_a_todo_waiting_on_the_user_shows_the_question_its_run_asked(self, mock_repo):
        """The model reads this block on every turn: it must see why each todo is still open."""
        doc = _todo_doc(
            waiting_on=WaitingOn.TIME, scheduled_at=datetime.now(UTC) + timedelta(days=2, hours=1)
        )
        mock_repo.list_active_tracked.return_value = [doc]

        with patch(
            f"{_MOD}.open_todo_questions",
            AsyncMock(return_value={doc.id: "Keep newsletters out?"}),
        ) as asked:
            line = (await TrackedTodoService.get_active_tracked_summary(USER_ID)).split("\n")[1]

        asked.assert_awaited_once_with(USER_ID)
        assert (
            'next check in 2d | waiting on the user\'s answer to "Keep newsletters out?" | ID:'
            in line
        )

    async def test_a_completed_running_todo_is_not_pinned(self, mock_repo):
        mock_repo.list_active_tracked.return_value = [_parent()]
        mock_repo.get.return_value = _child(completed=True)

        summary = await TrackedTodoService.get_active_tracked_summary(
            USER_ID, active_todo_id=_CHILD_ID
        )

        assert [line.split('"')[1] for line in summary.split("\n")[1:]] == ["Inbox desk"]


def test_the_template_opens_on_standing_rules_and_is_already_in_shape() -> None:
    canvas = CANVAS_TEMPLATE.format(title="Inbox desk")

    assert normalize_canvas(canvas) == (canvas, None)
    assert re.findall(r"^## (.+)$", canvas, re.MULTILINE) == list(CANVAS_SECTIONS)


class TestStartingCanvas:
    def test_without_rules_it_is_the_template(self) -> None:
        assert starting_canvas("Inbox desk") == CANVAS_TEMPLATE.format(title="Inbox desk")

    def test_rules_open_the_standing_rules_section_under_its_comment_in_order(self) -> None:
        template = CANVAS_TEMPLATE.format(title="Inbox desk")

        canvas = starting_canvas("Inbox desk", ["Brief me by 9", "Never send a draft"])

        assert canvas == template.replace(
            "-->\n\n## Done when",
            "-->\n- Brief me by 9\n- Never send a draft\n\n## Done when",
            1,
        )
        assert normalize_canvas(canvas) == (canvas, None)

    def test_a_title_that_reads_like_the_heading_leaves_the_rules_in_their_section(self) -> None:
        template = CANVAS_TEMPLATE.format(title="## Standing rules")

        canvas = starting_canvas("## Standing rules", ["Brief me by 9"])

        assert canvas == template.replace(
            "-->\n\n## Done when", "-->\n- Brief me by 9\n\n## Done when", 1
        )


class TestCompleteTrackedTodo:
    async def test_false_for_missing_todo(self, mock_repo, mock_deps):
        assert (
            await TrackedTodoService.complete_tracked_todo(
                TODO_ID, USER_ID, "done", by=TodoCompleter.GAIA
            )
            is False
        )
        mock_deps.record.assert_not_awaited()

    async def test_idempotent_for_already_completed(self, mock_repo, mock_deps):
        mock_repo.get.return_value = _todo_doc(completed=True)

        assert (
            await TrackedTodoService.complete_tracked_todo(
                TODO_ID, USER_ID, "done", by=TodoCompleter.GAIA
            )
            is True
        )
        mock_deps.record.assert_not_awaited()
        mock_repo.update.assert_not_awaited()

    async def test_appends_log_marks_completed_and_keeps_its_folder_label(
        self, mock_repo, mock_deps
    ):
        mock_repo.get.return_value = _todo_doc()

        ok = await TrackedTodoService.complete_tracked_todo(
            TODO_ID, USER_ID, "Wrapped it up", by=TodoCompleter.GAIA
        )

        assert ok is True
        assert mock_repo.get.await_args_list[0] == call(TODO_ID, user_id=USER_ID)
        mock_deps.record.assert_awaited_once_with(
            TODO_ID, USER_ID, TodoActivityEvent.COMPLETED, "Wrapped it up"
        )

        update = mock_repo.update.await_args.kwargs["update"]
        assert update.completed is True
        assert update.completed_at is not None
        assert update.vfs_path == f"/workspace/gaia-tasks/{TODO_ID}"
        mock_deps.mark.assert_awaited_once_with(TODO_ID, completed=True)
        mock_deps.sync.assert_called_once_with(USER_ID)

    @pytest.mark.parametrize("by", list(TodoCompleter))
    async def test_the_completion_records_who_finished_it(self, mock_repo, mock_deps, by):
        mock_repo.get.return_value = _todo_doc()

        await TrackedTodoService.complete_tracked_todo(TODO_ID, USER_ID, "done", by=by)

        assert mock_repo.update.await_args.kwargs["update"].completed_by is by

    async def test_completion_stops_the_todo_watching(self, mock_repo, mock_deps):
        # Teardown lives inside completion rather than at its callers (tool, sweep,
        # worker) so no completion path can forget it and strand a live trigger.
        mock_repo.get.return_value = _todo_doc()

        await TrackedTodoService.complete_tracked_todo(
            TODO_ID, USER_ID, "done", by=TodoCompleter.GAIA
        )

        mock_deps.teardown.assert_awaited_once_with(TODO_ID, USER_ID, reason="completed")

    async def test_an_already_completed_todo_does_not_tear_down_again(self, mock_repo, mock_deps):
        mock_repo.get.return_value = _todo_doc(completed=True)

        await TrackedTodoService.complete_tracked_todo(
            TODO_ID, USER_ID, "done", by=TodoCompleter.GAIA
        )

        mock_deps.teardown.assert_not_awaited()

    async def test_missing_vfs_path_falls_back_to_derived_workspace_label(
        self, mock_repo: MagicMock, mock_deps: SimpleNamespace
    ) -> None:
        """A doc with no stored label must get the derived /workspace-scoped one — never None, never derived from the wrong id."""
        mock_repo.get.return_value = _todo_doc(vfs_path=None)

        ok = await TrackedTodoService.complete_tracked_todo(
            TODO_ID, USER_ID, "done", by=TodoCompleter.GAIA
        )

        assert ok is True
        update = mock_repo.update.await_args.kwargs["update"]
        assert update.vfs_path == f"/workspace/gaia-tasks/{TODO_ID}"

    async def test_legacy_user_scoped_label_is_healed_on_completion(
        self, mock_repo: MagicMock, mock_deps: SimpleNamespace
    ) -> None:
        """A doc still storing the host-side /users/<uid> label must not have it persisted back on completion."""
        mock_repo.get.return_value = _todo_doc(vfs_path=f"/users/{USER_ID}/todos/{TODO_ID}")

        ok = await TrackedTodoService.complete_tracked_todo(
            TODO_ID, USER_ID, "done", by=TodoCompleter.GAIA
        )

        assert ok is True
        update = mock_repo.update.await_args.kwargs["update"]
        assert update.vfs_path == f"/workspace/gaia-tasks/{TODO_ID}"


class TestGetActiveTrackedSummary:
    async def test_empty_string_without_docs(self, mock_repo):
        assert await TrackedTodoService.get_active_tracked_summary(USER_ID) == ""

    @pytest.mark.regression
    async def test_stored_user_scoped_vfs_path_never_leaks_into_agent_context(
        self, mock_repo: MagicMock, mock_deps: SimpleNamespace
    ) -> None:
        """Old docs store vfs_path as /users/<uid>/todos/<id> — that host-side path must never reach the LLM."""
        stale_doc = _todo_doc(vfs_path=f"/users/{USER_ID}/todos/{TODO_ID}")
        mock_repo.list_active_tracked.return_value = [stale_doc]

        summary = await TrackedTodoService.get_active_tracked_summary(USER_ID)

        assert USER_ID not in summary
        assert "/users/" not in summary

    async def test_summary_names_the_absolute_notes_folder(self, mock_repo):
        """A real model read gaia-tasks/<folder>/canvas.md relative and got file not found before retrying with the absolute path."""
        mock_repo.list_active_tracked.return_value = [
            _todo_doc(id="66f838cc8829054e5f10e407", title="Fix the thing")
        ]

        summary = await TrackedTodoService.get_active_tracked_summary(USER_ID)

        assert "files: /workspace/gaia-tasks/fix-the-thing-5f10e407/" in summary

    async def test_renders_summary_lines(self, mock_repo):
        mock_repo.list_active_tracked.return_value = [_todo_doc()]

        summary = await TrackedTodoService.get_active_tracked_summary(USER_ID)

        lines = summary.split("\n")
        assert lines[0] == "ACTIVE TRACKED TODOS:"
        assert '"Prepare Q3 report" [work]' in lines[1]
        assert "ID: todo-1" in lines[1]
        assert "VFS" not in lines[1]
        assert USER_ID not in lines[1]
        assert lines[1].endswith("2d old, updated 0d ago") or "d old" in lines[1]

    async def test_active_todo_pinned_with_star(self, mock_repo):
        docs = [
            _todo_doc(id="todo-2", title="Second"),
            _todo_doc(id="todo-3", title="Third"),
        ]
        mock_repo.list_active_tracked.return_value = docs

        summary = await TrackedTodoService.get_active_tracked_summary(
            USER_ID, active_todo_id="todo-3"
        )

        lines = summary.split("\n")
        assert lines[1].startswith('  ⭐ ACTIVE "Third"')
        assert lines[2].startswith('  "Second"')

    async def test_due_and_overdue_suffixes(self, mock_repo):
        now = datetime.now(UTC)
        docs = [
            _todo_doc(id="todo-due", title="Due soon", due_date=now + timedelta(days=3, hours=1)),
            _todo_doc(id="todo-late", title="Late", due_date=now - timedelta(days=3, hours=23)),
        ]
        mock_repo.list_active_tracked.return_value = docs

        summary = await TrackedTodoService.get_active_tracked_summary(USER_ID)

        assert " due(3d)" in summary.split("\n")[1]
        assert " OVERDUE(4d)" in summary.split("\n")[2]


class TestSystemLog:
    async def test_appends_formatted_entry(self, mock_repo, mock_deps):
        await TrackedTodoService.system_log(TODO_ID, USER_ID, "rescheduled", "Retry at 9am")

        entry = mock_deps.append_log.await_args.args[2]
        assert "[rescheduled]" in entry
        assert "Retry at 9am" in entry


class TestScheduleExecution:
    async def test_the_job_is_armed_for_its_occurrence(self, mock_repo, mock_deps):
        pool = AsyncMock()
        mock_deps.pool.return_value = pool
        when = datetime.now(UTC) + timedelta(hours=1)

        ok = await TrackedTodoService.schedule_execution(TODO_ID, when)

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

        await TrackedTodoService.schedule_execution(TODO_ID, due, defer_until=later)

        kwargs = pool.enqueue_job.await_args.kwargs
        assert kwargs["scheduled_for"] == occurrence_stamp(due)
        assert kwargs["_defer_until"] == later

    async def test_a_naive_time_is_stamped_as_the_utc_instant_mongo_stores(
        self, mock_repo, mock_deps
    ):
        pool = AsyncMock()
        mock_deps.pool.return_value = pool
        naive = datetime(2026, 9, 27, 10, 0, 0)

        await TrackedTodoService.schedule_execution(TODO_ID, naive)

        aware = naive.replace(tzinfo=UTC)
        kwargs = pool.enqueue_job.await_args.kwargs
        assert kwargs["scheduled_for"] == occurrence_stamp(aware)
        # A naive defer time would be read as the worker's local time, not UTC.
        assert kwargs["_defer_until"] == aware

    async def test_false_when_the_occurrence_is_already_queued(self, mock_repo, mock_deps):
        pool = AsyncMock()
        pool.enqueue_job.return_value = None
        mock_deps.pool.return_value = pool

        assert await TrackedTodoService.schedule_execution(TODO_ID, datetime.now(UTC)) is False

    async def test_a_queue_failure_propagates(self, mock_repo, mock_deps):
        """Every caller persisted scheduled_at first; hiding the failure hid a todo that never runs."""
        mock_deps.pool.side_effect = RuntimeError("redis down")

        with pytest.raises(RuntimeError, match="redis down"):
            await TrackedTodoService.schedule_execution(TODO_ID, datetime.now(UTC))


class TestArchiveTrackedTodo:
    async def test_completes_with_the_reason_on_the_timeline(self, mock_repo, mock_deps):
        mock_repo.get.return_value = _todo_doc()

        ok = await TrackedTodoService.archive_tracked_todo(TODO_ID, USER_ID, "expired")

        assert ok is True
        mock_deps.record.assert_awaited_once_with(
            TODO_ID, USER_ID, TodoActivityEvent.COMPLETED, "Auto-archived: expired"
        )
        assert mock_repo.update.await_args.kwargs["update"].completed_by is TodoCompleter.SYSTEM

    async def test_false_when_completion_fails(self, mock_repo, mock_deps):
        mock_repo.get.return_value = None

        assert await TrackedTodoService.archive_tracked_todo(TODO_ID, USER_ID, "expired") is False

    async def test_false_when_unexpected_error(self, mock_repo, mock_deps):
        mock_repo.get.return_value = _todo_doc()
        mock_repo.update.side_effect = RuntimeError("boom")

        assert await TrackedTodoService.archive_tracked_todo(TODO_ID, USER_ID, "expired") is False


class TestSingleton:
    def test_module_singleton_is_an_instance(self):
        assert isinstance(tracked_todo_service, TrackedTodoService)

    def test_priority_default_is_none(self):
        assert Priority.NONE.value == "none"


_CLEAN_CANVAS = (
    "# T\n\n## Standing rules\n\n## Done when\n\n## Evidence\n\n## Key Details\nk\n\n"
    "## Current State\n\n## Context\n\n## Learnings\n"
)


class TestMigrateLegacyCanvas:
    LEGACY = (
        "# T\n\n## Key Details\nk\n\n## Activity Log\n- did x\n\n"
        "## Timeline\n- 2026-01-02T00:00:00+00:00 second\n- 2026-01-01T00:00:00+00:00 first\n\n"
        "## Learnings\n"
    )

    async def test_legacy_canvas_is_split_into_both_fields(self):
        doc = _todo_doc(canvas_content=self.LEGACY, activity_content=None)
        with patch(
            f"{_MOD}.repair_notes", new_callable=AsyncMock, return_value=_todo_doc()
        ) as write:
            assert await TrackedTodoService.normalize_stored_canvas(doc) is True

        notes = write.await_args.args[2]
        assert write.await_args.args[:2] == (doc.id, doc.user_id)
        assert write.await_args.kwargs["expected_updated_at"] == doc.updated_at
        assert "## Activity Log" not in notes.canvas_content
        assert "## Timeline" not in notes.canvas_content
        assert notes.activity_content.index("first") < notes.activity_content.index("second")
        assert "did x" in notes.activity_content

    async def test_moved_legacy_entries_come_before_existing_activity(self):
        doc = _todo_doc(canvas_content=self.LEGACY, activity_content="- already here")
        with patch(
            f"{_MOD}.repair_notes", new_callable=AsyncMock, return_value=_todo_doc()
        ) as write:
            await TrackedTodoService.normalize_stored_canvas(doc)

        activity = write.await_args.args[2].activity_content
        assert activity == (
            "- 2026-01-01T00:00:00+00:00 first\n\n- 2026-01-02T00:00:00+00:00 second\n\n"
            "- did x\n\n- already here"
        )

    async def test_clean_canvas_is_not_touched(self):
        doc = _todo_doc(canvas_content=_CLEAN_CANVAS)
        with patch(f"{_MOD}.repair_notes", new_callable=AsyncMock) as write:
            assert await TrackedTodoService.normalize_stored_canvas(doc) is False

        write.assert_not_awaited()

    async def test_empty_canvas_is_not_touched(self):
        doc = _todo_doc(canvas_content=None)
        with patch(f"{_MOD}.repair_notes", new_callable=AsyncMock) as write:
            assert await TrackedTodoService.normalize_stored_canvas(doc) is False

        write.assert_not_awaited()

    async def test_revision_race_retries_once_against_fresh_content(self, mock_repo):
        stale = _todo_doc(canvas_content=self.LEGACY, activity_content=None)
        fresh = _todo_doc(
            canvas_content=self.LEGACY,
            activity_content="- fresh here",
            updated_at=datetime.now(UTC),
        )
        mock_repo.get.return_value = fresh
        with patch(
            f"{_MOD}.repair_notes",
            new_callable=AsyncMock,
            side_effect=[None, _todo_doc()],
        ) as write:
            assert await TrackedTodoService.normalize_stored_canvas(stale) is True

        mock_repo.get.assert_awaited_once_with(stale.id, user_id=stale.user_id)
        assert write.await_count == 2
        assert write.await_args_list[0].args[:2] == (stale.id, stale.user_id)
        assert write.await_args_list[1].args[:2] == (fresh.id, fresh.user_id)
        assert write.await_args_list[0].kwargs["expected_updated_at"] == stale.updated_at
        assert write.await_args_list[1].kwargs["expected_updated_at"] == fresh.updated_at
        assert write.await_args_list[1].args[2].canvas_content == _CLEAN_CANVAS
        assert write.await_args_list[1].args[2].activity_content == (
            "- 2026-01-01T00:00:00+00:00 first\n\n- 2026-01-02T00:00:00+00:00 second\n\n"
            "- did x\n\n- fresh here"
        )

    async def test_fresh_doc_already_clean_skips_retry(self, mock_repo):
        """When the re-read doc has no legacy sections, the migration gives up instead of reporting a write it never made."""
        fresh = _todo_doc(
            canvas_content=_CLEAN_CANVAS,
            updated_at=datetime.now(UTC),
        )
        mock_repo.get.return_value = fresh
        with patch(f"{_MOD}.repair_notes", new_callable=AsyncMock, return_value=None) as write:
            assert (
                await TrackedTodoService.normalize_stored_canvas(
                    _todo_doc(canvas_content=self.LEGACY)
                )
                is False
            )

        write.assert_awaited_once()

    async def test_vanished_todo_is_not_retried(self, mock_repo):
        mock_repo.get.return_value = None
        with patch(f"{_MOD}.repair_notes", new_callable=AsyncMock, return_value=None) as write:
            assert (
                await TrackedTodoService.normalize_stored_canvas(
                    _todo_doc(canvas_content=self.LEGACY)
                )
                is False
            )

        write.assert_awaited_once()


class TestResumePausedFor:
    @pytest.fixture(autouse=True)
    def _held_events(self, fake_redis):
        """Back the held-event replay with real list semantics; nothing is held unless a test holds it."""
        return fake_redis

    async def test_one_todo_that_cannot_resume_does_not_strand_the_rest(self, mock_repo):
        stuck = _todo_doc(pause_reason="subscription_lapsed")
        fine = _todo_doc(id="todo-2", pause_reason="subscription_lapsed")
        mock_repo.find_paused_for_reason = AsyncMock(return_value=[stuck, fine])
        mock_repo.update = AsyncMock(side_effect=[ConnectionError("mongo blip"), None])

        with (
            patch(f"{_MOD}.log") as log,
            pytest.raises(ExceptionGroup, match=r"^1 paused tracked todo\(s\) could not resume"),
        ):
            await tracked_todo_service.resume_paused_for(
                USER_ID, DeactivationReason.SUBSCRIPTION_LAPSED
            )

        assert [c.args[0] for c in mock_repo.update.call_args_list] == [TODO_ID, "todo-2"]
        log.warning.assert_called_once_with(
            "tracked_todo.resume_failed",
            todo_id=TODO_ID,
            user_id=USER_ID,
            error="mongo blip",
            error_type="ConnectionError",
        )
        log.set.assert_called_once_with(
            tracked_todos_resumed=1, tracked_todos_resume_reason="subscription_lapsed"
        )

    async def test_activation_clears_the_pause_and_fires_a_missed_run_now(self, mock_repo):
        missed = datetime.now(UTC) - timedelta(hours=3)
        paused = _todo_doc(pause_reason="subscription_lapsed", scheduled_at=missed)
        unscheduled = _todo_doc(id="todo-2", pause_reason="subscription_lapsed")
        mock_repo.find_paused_for_reason = AsyncMock(return_value=[paused, unscheduled])
        schedule = AsyncMock(return_value=True)
        before = datetime.now(UTC)
        with patch.object(TrackedTodoService, "schedule_execution", schedule):
            async with captured_wide_event() as wide:
                resumed = await tracked_todo_service.resume_paused_for(
                    USER_ID, DeactivationReason.SUBSCRIPTION_LAPSED
                )

        assert resumed == 2
        assert (wide["tracked_todos_resumed"], wide["tracked_todos_resume_reason"]) == (
            2,
            "subscription_lapsed",
        )
        assert [(c.args, c.kwargs["user_id"]) for c in mock_repo.update.call_args_list] == [
            ((TODO_ID,), USER_ID),
            (("todo-2",), USER_ID),
        ]
        mock_repo.find_paused_for_reason.assert_awaited_once_with(
            USER_ID, DeactivationReason.SUBSCRIPTION_LAPSED
        )
        cleared = [
            c.kwargs["update"].model_dump(exclude_unset=True)
            for c in mock_repo.update.call_args_list
        ]
        assert cleared == [{"pause_reason": None}, {"pause_reason": None}]
        ((args, kwargs),) = [(c.args, c.kwargs) for c in schedule.await_args_list]
        assert args == (TODO_ID, missed)
        assert kwargs["defer_until"] >= before

    async def test_activation_replays_the_trigger_events_held_while_paused(self, mock_repo):
        paused = _todo_doc(pause_reason="subscription_lapsed")
        mock_repo.find_paused_for_reason = AsyncMock(return_value=[paused])
        with patch(
            f"{_MOD}.release_trigger_events_held_while_paused", AsyncMock(return_value=2)
        ) as release:
            resumed = await tracked_todo_service.resume_paused_for(
                USER_ID, DeactivationReason.SUBSCRIPTION_LAPSED
            )

        assert resumed == 1
        release.assert_awaited_once_with(TODO_ID)

    async def test_held_events_that_cannot_replay_keep_the_todo_paused_for_the_retry(
        self, mock_repo
    ):
        paused = _todo_doc(pause_reason="subscription_lapsed")
        mock_repo.find_paused_for_reason = AsyncMock(return_value=[paused])
        with (
            patch(
                f"{_MOD}.release_trigger_events_held_while_paused",
                AsyncMock(side_effect=ConnectionError("arq down")),
            ),
            pytest.raises(ExceptionGroup, match=r"^1 paused tracked todo\(s\) could not resume"),
        ):
            await tracked_todo_service.resume_paused_for(
                USER_ID, DeactivationReason.SUBSCRIPTION_LAPSED
            )

        writes = [
            c.kwargs["update"].model_dump(exclude_unset=True)
            for c in mock_repo.update.call_args_list
        ]
        assert writes == [
            {"pause_reason": None},
            {"pause_reason": DeactivationReason.SUBSCRIPTION_LAPSED},
        ]
        assert [(c.args, c.kwargs["user_id"]) for c in mock_repo.update.call_args_list] == [
            ((TODO_ID,), USER_ID),
            ((TODO_ID,), USER_ID),
        ]

    async def test_a_run_that_cannot_be_enqueued_stays_paused_for_the_retry(self, mock_repo):
        paused = _todo_doc(
            pause_reason="subscription_lapsed", scheduled_at=datetime.now(UTC) - timedelta(hours=1)
        )
        mock_repo.find_paused_for_reason = AsyncMock(return_value=[paused])
        with (
            patch.object(
                TrackedTodoService,
                "schedule_execution",
                AsyncMock(side_effect=ConnectionError("redis down")),
            ),
            pytest.raises(ExceptionGroup, match=r"^1 paused tracked todo\(s\) could not resume"),
        ):
            await tracked_todo_service.resume_paused_for(
                USER_ID, DeactivationReason.SUBSCRIPTION_LAPSED
            )

        writes = [
            c.kwargs["update"].model_dump(exclude_unset=True)
            for c in mock_repo.update.call_args_list
        ]
        assert writes == [
            {"pause_reason": None},
            {"pause_reason": DeactivationReason.SUBSCRIPTION_LAPSED},
        ]
        assert [(c.args, c.kwargs["user_id"]) for c in mock_repo.update.call_args_list] == [
            ((TODO_ID,), USER_ID),
            ((TODO_ID,), USER_ID),
        ]


class TestACreatedTodoNeedsANextStep:
    """Every caller of the service, not just the agent tool, gets the open-state rule."""

    @pytest.fixture(autouse=True)
    def _real_rule(self, mock_deps):
        mock_deps.open_state.side_effect = require_open_state

    async def test_a_todo_with_no_next_step_is_refused_and_nothing_is_written(
        self, mock_repo, mock_deps
    ):
        with pytest.raises(todo_errors.OpenStateError) as refused:
            await TrackedTodoService.create_tracked_todo(USER_ID, "Prepare Q3 report")

        assert any("waiting_on is missing" in problem for problem in refused.value.problems)
        assert any("scheduled_at is missing" in problem for problem in refused.value.problems)
        mock_deps.create.assert_not_awaited()
        mock_repo.update.assert_not_awaited()

    async def test_a_recurring_todo_needs_no_waiting_on(self, mock_repo, mock_deps):
        mock_deps.create.return_value = _todo_response()
        schedule = TodoUpdate(
            recurrence="daily", scheduled_at=datetime.now(UTC) + timedelta(days=1)
        )

        await TrackedTodoService.create_tracked_todo(USER_ID, "Brief me", schedule=schedule)

        mock_deps.create.assert_awaited_once()

    async def test_a_check_past_the_limit_is_refused_with_the_limit_named(
        self, mock_repo, mock_deps
    ):
        schedule = TodoUpdate(
            waiting_on=WaitingOn.TIME, scheduled_at=datetime.now(UTC) + timedelta(days=30)
        )

        with pytest.raises(todo_errors.OpenStateError) as refused:
            await TrackedTodoService.create_tracked_todo(USER_ID, "Prepare", schedule=schedule)

        assert "at most 14 days" in str(refused.value)
        mock_deps.create.assert_not_awaited()

    async def test_what_it_waits_on_is_saved_and_on_the_timeline(self, mock_repo, mock_deps):
        mock_deps.create.return_value = _todo_response()
        fixed = datetime(2026, 9, 13, 12, 0, tzinfo=UTC)
        schedule = TodoUpdate(waiting_on=WaitingOn.EVENT, scheduled_at=fixed + timedelta(days=2))

        with patch(f"{_MOD}.datetime") as m_now:
            m_now.now.return_value = fixed
            await TrackedTodoService.create_tracked_todo(
                USER_ID, "Raj", source_conversation_id="00f7c88f-4ac1-4169", schedule=schedule
            )

        update = mock_repo.update.await_args.kwargs["update"]
        assert update.waiting_on is WaitingOn.EVENT
        assert update.activity_content.splitlines()[-1] == (
            "- 2026-09-13T12:00:00+00:00 [waiting_changed] waiting on event, "
            "by GAIA in conversation 00f7c88f"
        )
