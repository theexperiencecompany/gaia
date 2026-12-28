"""The day review: one hidden nightly todo per payer, and the limits on the chats it wakes."""

from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import fakeredis.aioredis
from langchain_core.runnables import RunnableConfig
import pytest

from app.agents.tools.day_review_tools import wake_chat
from app.api.v1.middleware.tiered_rate_limiter import CostBudgetExceededException
from app.config.rate_limits import PRIMARY_METERED_FEATURE
from app.constants.agents import AgentTag
from app.constants.todos import (
    DAY_REVIEW_RECURRENCE,
    DAY_REVIEW_REF_ID,
    DAY_REVIEW_TITLE,
    WAKE_REVIEWED_CHAT_TASK,
)
from app.constants.workflows import WorkflowDelivery
from app.models.chat_models import ConversationSource
from app.models.conversation_log_models import (
    LoggedEntry,
    StopBy,
    StopRequested,
    UserMessage,
)
from app.models.todo_models import ExternalRef, ExternalRefSource, TodoDocument, TodoUpdate
from app.services.todos import day_review
from app.services.todos.day_review import WakeRefusal, provision_day_review, schedule_wake
from app.workers.tasks import day_review_tasks
from app.workers.tasks.day_review_tasks import wake_reviewed_chat
from tests.helpers import last_await

MODULE = "app.services.todos.day_review"
USER_ID = "507f1f77bcf86cd799439011"
REVIEW_ID = "66f838cc8829054e5f10e401"
MORNING = datetime(2099, 12, 28, 8, tzinfo=UTC)
NOTE = "You never sent the deck. Send it."


def _todo(source: ExternalRefSource, **fields: object) -> TodoDocument:
    ref = ExternalRef(source=source, id=DAY_REVIEW_REF_ID)
    return TodoDocument.model_validate(
        {"id": REVIEW_ID, "user_id": USER_ID, "title": "t", "external_ref": ref, **fields}
    )


def _logged(entry: UserMessage | StopRequested) -> LoggedEntry:
    return LoggedEntry(seq=9, at=MORNING, entry=entry)


@pytest.fixture
def seams() -> Iterator[SimpleNamespace]:
    """Set up a chat the user writes in, at 3am, with an empty night behind it."""
    chats = SimpleNamespace(
        get_source=AsyncMock(return_value=ConversationSource.WEB),
        get_todo_id=AsyncMock(return_value=None),
        log_head=AsyncMock(return_value=8),
    )
    log = SimpleNamespace(read_log=AsyncMock(return_value=[]))
    sessions = SimpleNamespace(get_by_conversation_id=AsyncMock(return_value=None))
    enqueue = AsyncMock()
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    with (
        patch(f"{MODULE}.conversation_repository", chats),
        patch(f"{MODULE}.conversation_log_repository", log),
        patch(f"{MODULE}.bot_session_repository", sessions),
        patch(f"{MODULE}.enqueue_worker_job", enqueue),
        patch(f"{MODULE}.RedisPoolManager.get_pool", AsyncMock(return_value="pool")),
        patch(f"{MODULE}.redis_cache", SimpleNamespace(client=redis)),
        patch(f"{MODULE}.quiet_hours_end", AsyncMock(return_value=MORNING)) as morning,
    ):
        yield SimpleNamespace(
            chats=chats, log=log, sessions=sessions, enqueue=enqueue, morning=morning
        )


@pytest.mark.unit
class TestSchedulingAWake:
    async def test_the_chat_wakes_when_quiet_hours_end(self, seams: SimpleNamespace) -> None:
        assert await schedule_wake(USER_ID, "c1", NOTE) is None

        seams.enqueue.assert_awaited_once_with(
            "pool", WAKE_REVIEWED_CHAT_TASK, USER_ID, "c1", NOTE, _defer_until=MORNING
        )
        seams.morning.assert_awaited_once_with(USER_ID, or_default=True)

    async def test_a_wake_that_could_not_be_queued_leaves_its_place_for_the_retry(
        self, seams: SimpleNamespace
    ) -> None:
        seams.enqueue.side_effect = ConnectionError("redis went away")
        with pytest.raises(ConnectionError):
            await schedule_wake(USER_ID, "c1", NOTE)

        seams.enqueue.side_effect = None
        assert await schedule_wake(USER_ID, "c1", NOTE) is None

    async def test_a_night_wakes_two_chats_and_each_once(self, seams: SimpleNamespace) -> None:
        outcomes = [await schedule_wake(USER_ID, chat, NOTE) for chat in ("c1", "c1", "c2", "c3")]

        assert outcomes == [None, WakeRefusal.ALREADY_TONIGHT, None, WakeRefusal.NIGHT_IS_FULL]
        assert seams.enqueue.await_count == 2

    @pytest.mark.parametrize(
        "source", [None, ConversationSource.MCP, ConversationSource.BACKGROUND]
    )
    async def test_a_chat_the_user_does_not_write_in_never_wakes(
        self, seams: SimpleNamespace, source: ConversationSource | None
    ) -> None:
        seams.chats.get_source.return_value = source

        assert await schedule_wake(USER_ID, "c1", NOTE) is WakeRefusal.NOT_THEIR_CHAT
        seams.enqueue.assert_not_awaited()

    async def test_a_todos_own_chat_never_wakes(self, seams: SimpleNamespace) -> None:
        seams.chats.get_todo_id.return_value = "some-todo"

        assert await schedule_wake(USER_ID, "c1", NOTE) is WakeRefusal.NOT_THEIR_CHAT

    @pytest.mark.parametrize(
        ("channel", "refusal"), [("C1", WakeRefusal.SHARED_CHANNEL), (None, None), ("U1", None)]
    )
    async def test_only_a_direct_message_wakes_on_a_chat_app(
        self, seams: SimpleNamespace, channel: str | None, refusal: WakeRefusal | None
    ) -> None:
        seams.sessions.get_by_conversation_id.return_value = SimpleNamespace(
            channel_id=channel, platform_user_id="U1"
        )

        assert await schedule_wake(USER_ID, "c1", NOTE) is refusal


@pytest.mark.unit
class TestWakingTheChat:
    @pytest.fixture
    def deliver(self, seams: SimpleNamespace) -> Iterator[AsyncMock]:
        with (
            patch.object(day_review_tasks, "deliver_to_executor", AsyncMock()) as deliver,
            patch.object(day_review_tasks, "require_owner", AsyncMock(return_value="owner")),
            patch.object(day_review_tasks, "capture"),
            patch.object(day_review_tasks, "is_paid", AsyncMock(return_value=True)) as paid,
            patch.object(day_review_tasks, "enforce_cost_budget", AsyncMock()) as budget,
        ):
            deliver.paid = paid
            deliver.budget = budget
            yield deliver

    async def test_a_plan_that_ended_overnight_wakes_nothing(self, deliver: AsyncMock) -> None:
        deliver.paid.return_value = False

        assert await wake_reviewed_chat({}, USER_ID, "c1", NOTE) == "not_woken:c1 (unpaid)"
        deliver.assert_not_awaited()

    async def test_a_spent_allowance_leaves_the_chat_asleep_and_free_to_wake_later(
        self, deliver: AsyncMock
    ) -> None:
        deliver.budget.side_effect = CostBudgetExceededException(
            feature=PRIMARY_METERED_FEATURE, current_plan="pro"
        )
        assert await wake_reviewed_chat({}, USER_ID, "c1", NOTE) == "not_woken:c1 (allowance_spent)"
        deliver.assert_not_awaited()

        deliver.budget.side_effect = None
        assert await wake_reviewed_chat({}, USER_ID, "c1", NOTE) == "woken:c1"

    async def test_the_chat_gets_the_note_and_is_told_to_check_first(
        self, deliver: AsyncMock
    ) -> None:
        assert await wake_reviewed_chat({}, USER_ID, "c1", NOTE) == "woken:c1"

        (chat, owner, task), kwargs = last_await(deliver)
        assert (chat, owner, kwargs) == ("c1", "owner", {"tag": AgentTag.LOOKING_BACK})
        assert NOTE in task
        assert 'read_chat(chat="c1")' in task
        assert "check whether it is already done" in task

    async def test_a_job_run_again_does_not_repeat_the_work(self, deliver: AsyncMock) -> None:
        await wake_reviewed_chat({}, USER_ID, "c1", NOTE)

        assert await wake_reviewed_chat({}, USER_ID, "c1", NOTE) == (
            "not_woken:c1 (still_unanswered)"
        )
        assert deliver.await_count == 1

    async def test_only_the_user_writing_there_opens_the_chat_again(
        self, seams: SimpleNamespace, deliver: AsyncMock
    ) -> None:
        await wake_reviewed_chat({}, USER_ID, "c1", NOTE)
        seams.log.read_log.return_value = [_logged(StopRequested(id="s", by=StopBy.GAIA))]
        assert await schedule_wake(USER_ID, "c1", NOTE) is WakeRefusal.STILL_UNANSWERED

        seams.log.read_log.return_value = [
            _logged(UserMessage(id="m", text="thanks", surface=ConversationSource.WEB))
        ]
        assert await schedule_wake(USER_ID, "c1", NOTE) is None
        assert seams.log.read_log.await_args.kwargs["after_seq"] == 8


@pytest.mark.unit
class TestWakeChatTool:
    @pytest.mark.parametrize(
        ("source", "said"),
        [
            (ExternalRefSource.DAY_REVIEW, "That chat wakes in the morning with your message."),
            (ExternalRefSource.INBOX_DESK, "Not woken: only the nightly day review wakes chats."),
        ],
    )
    async def test_only_the_day_review_wakes_chats(
        self, seams: SimpleNamespace, source: ExternalRefSource, said: str
    ) -> None:
        config: RunnableConfig = {"configurable": {"user_id": USER_ID, "active_todo_id": REVIEW_ID}}
        with patch.object(day_review.todo_repository, "get", AsyncMock(return_value=_todo(source))):
            out = await wake_chat.ainvoke({"conversation_id": "c1", "message": NOTE}, config)

        assert out == said
        assert seams.enqueue.await_count == (source is ExternalRefSource.DAY_REVIEW)


@pytest.mark.unit
class TestProvisioning:
    @pytest.fixture
    def todos(self) -> Iterator[SimpleNamespace]:
        async def update(_id: str, *, user_id: str, update: TodoUpdate) -> TodoDocument:
            todos.review = todos.review.model_copy(update=update.model_dump(exclude_unset=True))
            return todos.review

        todos = SimpleNamespace(
            review=_todo(ExternalRefSource.DAY_REVIEW, scheduled_at=MORNING),
            find_open_by_external_ref=AsyncMock(return_value=None),
            get=AsyncMock(side_effect=lambda *_a, **_k: todos.review),
            update=AsyncMock(side_effect=update),
            create=AsyncMock(
                return_value=SimpleNamespace(todo=SimpleNamespace(id=REVIEW_ID), reopened=False)
            ),
            paid=AsyncMock(return_value=True),
            arm=AsyncMock(),
        )
        with (
            patch(f"{MODULE}.todo_repository", todos),
            patch(f"{MODULE}.tracked_todo_service.create_tracked_todo", todos.create),
            patch(f"{MODULE}.is_paid", todos.paid),
            patch(f"{MODULE}.schedule_execution", todos.arm),
            patch(
                f"{MODULE}.user_repository.get_hours",
                AsyncMock(return_value=SimpleNamespace(timezone="Asia/Kolkata")),
            ),
            patch(f"{MODULE}.capture"),
        ):
            yield todos

    async def test_a_payer_gets_a_silent_nightly_review_with_its_notes(
        self, todos: SimpleNamespace
    ) -> None:
        await provision_day_review(USER_ID)

        assert todos.create.await_args.args == (USER_ID, DAY_REVIEW_TITLE)
        made = todos.create.await_args.kwargs
        assert made["delivery"] is WorkflowDelivery.SILENT
        assert made["external_ref"].source.hidden
        assert made["reads_only_from_apps"] is True
        assert made["schedule"].recurrence == DAY_REVIEW_RECURRENCE
        # 03:00 in Kolkata is 21:30 UTC.
        at = made["schedule"].scheduled_at.astimezone(UTC)
        assert (at.hour, at.minute) == (21, 30)
        assert todos.update.await_args.kwargs["update"].observations_content.startswith(
            "# Observations"
        )
        todos.arm.assert_awaited_once_with(REVIEW_ID, MORNING)

    async def test_an_open_review_is_armed_again_and_keeps_its_notes(
        self, todos: SimpleNamespace
    ) -> None:
        kept = todos.review.model_copy(update={"observations_content": "# Observations\n- kept"})
        todos.find_open_by_external_ref.return_value = kept

        await provision_day_review(USER_ID)

        todos.create.assert_not_awaited()
        todos.update.assert_not_awaited()
        todos.arm.assert_awaited_once_with(REVIEW_ID, MORNING)

    async def test_a_review_cut_off_before_its_notes_or_schedule_gets_both(
        self, todos: SimpleNamespace
    ) -> None:
        todos.review = _todo(ExternalRefSource.DAY_REVIEW)
        todos.find_open_by_external_ref.return_value = todos.review

        await provision_day_review(USER_ID)

        assert str(todos.review.observations_content).startswith("# Observations")
        assert todos.review.recurrence == DAY_REVIEW_RECURRENCE
        todos.arm.assert_awaited_once_with(REVIEW_ID, todos.review.scheduled_at)

    async def test_a_night_missed_while_unpaid_is_not_made_up(self, todos: SimpleNamespace) -> None:
        past = datetime(2026, 1, 2, tzinfo=UTC)
        todos.review = _todo(ExternalRefSource.DAY_REVIEW, scheduled_at=past)
        todos.find_open_by_external_ref.return_value = todos.review

        await provision_day_review(USER_ID)

        ((_, armed),) = [c.args for c in todos.arm.await_args_list]
        assert armed > datetime.now(UTC)
        assert todos.review.scheduled_at == armed

    async def test_someone_not_paying_gets_none(self, todos: SimpleNamespace) -> None:
        todos.paid.return_value = False

        await provision_day_review(USER_ID)

        todos.create.assert_not_awaited()
        todos.arm.assert_not_awaited()
