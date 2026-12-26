"""A question to the user: kept as its owner's wait, closed once, and its answer resuming the run."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.agents.prompts.wait_prompts import question_answered_brief
from app.constants.todos import EXECUTE_TRACKED_TODO_TASK
from app.constants.waits import (
    QUESTION_ANSWERED_TRIGGER,
    WAIT_MET_CONTEXT_KEY,
    WaitCondition,
    WaiterKind,
)
from app.models.agent_config import AgentConfigurableView
from app.models.typed_answer import TypedAnswer
from app.models.wait_models import QuestionAnsweredPayload, WaitDocument, WaitKey, WaitUpdate
from app.services.question_service import (
    QuestionNotResumedError,
    ask_question,
    close_question,
    open_question_of,
    open_todo_questions,
    questions_asked_in,
    resume_with_answer,
    take_question_of,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.agents import QuestionAnswered, QuestionAsked
from tests.factories import stable_object_id
from tests.helpers import present

MODULE = "app.services.question_service"
USER = "6812f0b3c9a14e2b7d5a91cc"
QUESTION = WaitCondition.QUESTION_ANSWERED
TODO_RUN = AgentConfigurableView(
    conversation_id="todo-chat",
    active_todo_id="todo-1",
    execution_mode="background",
    stream_id="stream-1",
)


def _question(
    wait_id: str = "60c5590f72eef292f9545afc",
    asked_at: datetime = datetime(2026, 12, 4, 11, 0, tzinfo=UTC),
    *,
    waiter: WaiterKind = WaiterKind.TODO,
    waiter_id: str = "todo-1",
    subject_id: str = "todo-chat",
) -> WaitDocument:
    return WaitDocument(
        id=stable_object_id(wait_id),
        user_id=USER,
        condition=QUESTION,
        subject_id=subject_id,
        subject_name="Which database?",
        waiter=waiter,
        waiter_id=waiter_id,
        created_at=asked_at,
    )


class TestAsking:
    async def test_the_question_is_kept_for_the_runs_owner_in_its_chat(self) -> None:
        kept = _question()
        with (
            patch(f"{MODULE}.wait_repository.keep", AsyncMock(return_value=kept)) as keep,
            patch(f"{MODULE}.capture") as capture,
        ):
            asked = await ask_question(
                TODO_RUN, USER, "Which database?", about="Notion", choices=["Tasks", "Projects"]
            )

        assert asked is kept
        keep.assert_awaited_once_with(
            WaitKey(
                user_id=USER,
                condition=QUESTION,
                subject_id="todo-chat",
                waiter=WaiterKind.TODO,
                waiter_id="todo-1",
            ),
            WaitUpdate(
                subject_name="Which database?",
                stream_id="stream-1",
                about="Notion",
                choices=["Tasks", "Projects"],
            ),
        )
        capture.assert_called_once_with(UserId(USER), QuestionAsked(waiter="todo"))

    async def test_a_run_speaking_for_nobody_cannot_ask(self) -> None:
        nobody = AgentConfigurableView(conversation_id="bg-conv", execution_mode="background")
        with patch(f"{MODULE}.wait_repository.keep", AsyncMock()) as keep:
            assert await ask_question(nobody, USER, "Which database?", about="Notion") is None

        keep.assert_not_awaited()


class TestClosing:
    @time_machine.travel(datetime(2026, 12, 4, 12, 0, tzinfo=UTC), tick=False)
    async def test_a_question_is_closed_once_and_says_how_long_it_waited(self) -> None:
        asked = _question(asked_at=datetime(2026, 12, 4, 9, 59, 30, tzinfo=UTC))
        with (
            patch(f"{MODULE}.wait_repository.take", AsyncMock(return_value=asked)) as take,
            patch(f"{MODULE}.capture") as capture,
        ):
            assert await close_question(asked, "event") is True

        take.assert_awaited_once_with(asked)
        capture.assert_called_once_with(
            UserId(USER), QuestionAnswered(via="event", waiter="todo", waited_minutes=120)
        )

    async def test_a_question_another_taker_closed_first_counts_once(self) -> None:
        with (
            patch(f"{MODULE}.wait_repository.take", AsyncMock(return_value=None)),
            patch(f"{MODULE}.capture") as capture,
        ):
            assert await close_question(_question(), "reply") is False

        capture.assert_not_called()

    async def test_a_waiters_open_question_is_read_and_closed_by_its_waiter(self) -> None:
        asked = _question()
        with (
            patch(
                f"{MODULE}.wait_repository.find_waiting", AsyncMock(return_value=[asked])
            ) as find,
            patch(f"{MODULE}.wait_repository.take", AsyncMock(return_value=asked)),
            patch(f"{MODULE}.capture") as capture,
        ):
            opened = await open_question_of(USER, WaiterKind.TODO, "todo-1")
            closed = await take_question_of(USER, WaiterKind.TODO, "todo-1", "new_run")

        assert opened == closed == asked
        assert [c.args for c in find.await_args_list] == [
            (USER, QUESTION, WaiterKind.TODO, "todo-1")
        ] * 2
        assert capture.call_args.args[1].via == "new_run"

    async def test_the_questions_asked_in_a_chat_are_read_oldest_first(self) -> None:
        older = _question().model_copy(update={"created_at": datetime(2026, 12, 1, tzinfo=UTC)})
        newer = _question().model_copy(update={"created_at": datetime(2026, 12, 2, tzinfo=UTC)})
        with patch(
            f"{MODULE}.wait_repository.find_met", AsyncMock(return_value=[newer, older])
        ) as find:
            asked = await questions_asked_in(USER, "chat-1")

        assert asked == [older, newer]
        find.assert_awaited_once_with(USER, QUESTION, "chat-1")

    async def test_each_todo_reads_the_question_it_waits_on(self) -> None:
        asked = [
            _question("60c5590f72eef292f9545afc"),
            _question("06f8faea3b5f697691b6d063", waiter_id="todo-2"),
        ]
        with patch(f"{MODULE}.wait_repository.find_open", AsyncMock(return_value=asked)) as found:
            questions = await open_todo_questions(USER)

        found.assert_awaited_once_with(USER, QUESTION, waiter=WaiterKind.TODO)
        assert questions == {"todo-1": "Which database?", "todo-2": "Which database?"}


class TestAnAnswerResumesTheRun:
    @pytest.fixture(autouse=True)
    def _closes(self):
        with patch(f"{MODULE}.close_question", AsyncMock(return_value=True)) as closed:
            yield closed

    async def test_a_todo_runs_again_on_the_thread_that_asked_with_the_answer(
        self, _closes
    ) -> None:
        pool = AsyncMock()
        with (
            patch(f"{MODULE}.RedisPoolManager.get_pool", AsyncMock(return_value=pool)),
            patch(f"{MODULE}.enqueue_worker_job", AsyncMock()) as enqueue,
        ):
            assert await resume_with_answer(
                _question(), "Use Tasks", "reply", typed="the tasks one"
            )

        _closes.assert_awaited_once_with(_question(), "reply")
        (to_pool, task, todo_id, origin), _ = present(enqueue.await_args)
        assert to_pool is pool
        assert (task, todo_id, origin.trigger_name) == (
            EXECUTE_TRACKED_TODO_TASK,
            "todo-1",
            QUESTION_ANSWERED_TRIGGER,
        )
        assert QuestionAnsweredPayload.model_validate(origin.payload) == QuestionAnsweredPayload(
            conversation_id="todo-chat",
            question="Which database?",
            answer="Use Tasks",
            typed="the tasks one",
        )

    async def test_what_code_says_of_an_event_is_not_the_users_own_answer(self) -> None:
        with (
            patch(f"{MODULE}.RedisPoolManager.get_pool", AsyncMock()),
            patch(f"{MODULE}.enqueue_worker_job", AsyncMock()) as enqueue,
        ):
            await resume_with_answer(_question(), "The user just connected Notion.", "event")

        origin = present(enqueue.await_args).args[3]
        assert QuestionAnsweredPayload.model_validate(origin.payload).typed is None

    async def test_an_answer_they_typed_is_theirs_for_the_workflows_next_run(self) -> None:
        """Regression: it reached the run as GAIA's note only, in the words of the choice it matched."""
        asked = _question(waiter=WaiterKind.WORKFLOW, waiter_id="wf-1")
        with patch(
            f"{MODULE}.WorkflowQueueService.queue_workflow_execution",
            AsyncMock(return_value=True),
        ) as queued:
            assert await resume_with_answer(asked, "Use Tasks", "reply", typed="the tasks one")

        queued.assert_awaited_once_with(
            "wf-1",
            USER,
            context={WAIT_MET_CONTEXT_KEY: question_answered_brief("Which database?", "Use Tasks")},
            answered=TypedAnswer(question="Which database?", words="the tasks one"),
        )

    async def test_a_workflow_fires_with_the_answer_in_its_context(self) -> None:
        asked = _question(waiter=WaiterKind.WORKFLOW, waiter_id="wf-1")
        with patch(
            f"{MODULE}.WorkflowQueueService.queue_workflow_execution",
            AsyncMock(return_value=True),
        ) as queued:
            assert await resume_with_answer(asked, "Use Tasks", "event") is True

        queued.assert_awaited_once_with(
            "wf-1",
            USER,
            context={WAIT_MET_CONTEXT_KEY: question_answered_brief("Which database?", "Use Tasks")},
            answered=None,
        )

    async def test_a_chats_executor_is_handed_the_answer_in_the_chat_that_asked(
        self, _closes
    ) -> None:
        """Regression: an answer given in a newer chat ran as a new task there and left the asking chat's work paused."""
        asked = _question(waiter=WaiterKind.CHAT, waiter_id="chat-a", subject_id="chat-a")
        with patch(
            "app.agents.core.background.executor_runner.deliver_to_executor", AsyncMock()
        ) as delivered:
            assert await resume_with_answer(asked, "the first one", "reply") is True

        _closes.assert_awaited_once_with(asked, "reply")
        (chat, user, task), _ = present(delivered.await_args)
        assert (chat, user.user_id, task) == (
            "chat-a",
            USER,
            question_answered_brief("Which database?", "the first one"),
        )

    async def test_a_workflow_that_cannot_be_queued_says_so(self) -> None:
        asked = _question(waiter=WaiterKind.WORKFLOW, waiter_id="wf-1")
        with (
            patch(
                f"{MODULE}.WorkflowQueueService.queue_workflow_execution",
                AsyncMock(return_value=False),
            ),
            pytest.raises(QuestionNotResumedError, match="wf-1"),
        ):
            await resume_with_answer(asked, "Use Tasks", "event")

    async def test_a_question_already_closed_resumes_nothing(self, _closes) -> None:
        _closes.return_value = False
        with patch(f"{MODULE}.enqueue_worker_job", AsyncMock()) as enqueue:
            assert await resume_with_answer(_question(), "Use Tasks", "reply") is False

        enqueue.assert_not_awaited()
