"""A question to the user: kept as its owner's wait, closed once, and its answer resuming the run."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.agents.prompts.wait_prompts import question_answered_brief
from app.constants.waits import (
    QUESTION_TTL,
    WaitCondition,
    WaiterKind,
)
from app.models.agent_config import AgentConfigurableView
from app.models.task_models import TaskAnswer, TaskDocument
from app.models.typed_answer import TypedAnswer
from app.models.wait_models import WaitDocument, WaitKey, WaitUpdate
from app.services.question_service import (
    ask_for_task,
    ask_question,
    close_question,
    open_question_of,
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
TASK_RUN = AgentConfigurableView(
    conversation_id="task-chat",
    active_task_id="task-1",
    execution_mode="background",
    stream_id="stream-1",
)


def _question(
    wait_id: str = "60c5590f72eef292f9545afc",
    asked_at: datetime = datetime(2026, 12, 4, 11, 0, tzinfo=UTC),
    *,
    waiter: WaiterKind = WaiterKind.TASK,
    waiter_id: str = "task-1",
    subject_id: str = "task-chat",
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
                TASK_RUN, USER, "Which database?", about="Notion", choices=["Tasks", "Projects"]
            )

        assert asked is kept
        keep.assert_awaited_once_with(
            WaitKey(
                user_id=USER,
                condition=QUESTION,
                subject_id="task-chat",
                waiter=WaiterKind.TASK,
                waiter_id="task-1",
            ),
            WaitUpdate(
                subject_name="Which database?",
                stream_id="stream-1",
                about="Notion",
                choices=["Tasks", "Projects"],
            ),
        )
        capture.assert_called_once_with(UserId(USER), QuestionAsked(waiter="task"))

    async def test_a_tasks_own_code_asks_with_no_run_to_go_on_with_the_answer(self) -> None:
        kept = _question()
        task = TaskDocument(id="6a86d47d4d42eebf6a5670b3", user_id=USER, title="T", assignee="gaia")
        with (
            patch(f"{MODULE}.wait_repository.keep", AsyncMock(return_value=kept)) as keep,
            patch(f"{MODULE}.capture") as capture,
        ):
            asked = await ask_for_task(
                task, "task-chat", "Which day?", about="Priya", choices=("Monday", "Friday")
            )

        assert asked is kept
        keep.assert_awaited_once_with(
            WaitKey(
                user_id=USER,
                condition=QUESTION,
                subject_id="task-chat",
                waiter=WaiterKind.TASK,
                waiter_id=task.id,
            ),
            WaitUpdate(
                subject_name="Which day?",
                stream_id=None,
                about="Priya",
                choices=["Monday", "Friday"],
            ),
        )
        capture.assert_called_once_with(UserId(USER), QuestionAsked(waiter="task"))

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
            UserId(USER), QuestionAnswered(via="event", waiter="task", waited_minutes=120)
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
            opened = await open_question_of(USER, WaiterKind.TASK, "task-1")
            closed = await take_question_of(USER, WaiterKind.TASK, "task-1", "new_run")

        assert opened == closed == asked
        assert [c.args for c in find.await_args_list] == [
            (USER, QUESTION, WaiterKind.TASK, "task-1")
        ] * 2
        assert capture.call_args.args[1].via == "new_run"

    async def test_a_message_answers_the_questions_of_the_last_days_oldest_first(self) -> None:
        now = datetime.now(UTC)
        older, newer, long_ago = (
            _question().model_copy(update={"created_at": now - ago})
            for ago in (timedelta(days=2), timedelta(days=1), QUESTION_TTL + timedelta(minutes=1))
        )
        with patch(
            f"{MODULE}.wait_repository.find_met",
            AsyncMock(return_value=[newer, long_ago, older]),
        ) as find:
            asked = await questions_asked_in(USER, "chat-1")

        assert asked == [older, newer]
        find.assert_awaited_once_with(USER, QUESTION, "chat-1")


class TestAnAnswerResumesTheRun:
    @pytest.fixture(autouse=True)
    def _closes(self):
        with (
            patch(f"{MODULE}.close_question", AsyncMock(return_value=True)) as closed,
            patch(f"{MODULE}.task_ask_repository.get", AsyncMock(return_value=None)),
            # What the task's page shows of it: tests/contracts/postgres/test_tasks_last_answer.py.
            patch(f"{MODULE}.keep_last_answer", AsyncMock()),
        ):
            yield closed

    @pytest.mark.parametrize("via", ["reply", "event"])
    async def test_a_task_goes_on_with_the_answer_and_only_what_they_typed_is_theirs(
        self, _closes, via: Literal["reply", "event"]
    ) -> None:
        """Regression: it reached the run as GAIA's note only, in the words of the choice it matched."""
        typed = "the tasks one" if via == "reply" else None
        # An agent asked it, whose thread it goes on with.
        asked = _question().model_copy(update={"stream_id": "s-1"})
        with patch(f"{MODULE}.task_event_repository.answer", AsyncMock(return_value=True)) as kept:
            assert await resume_with_answer(asked, "Use Tasks", via, typed=typed)

        _closes.assert_awaited_once_with(asked, via)
        assert present(kept.await_args).args[3] == TaskAnswer(
            note=question_answered_brief("Which database?", "Use Tasks"),
            conversation_id=asked.subject_id,
            answered=TypedAnswer(question="Which database?", words=typed) if typed else None,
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

    async def test_a_question_already_closed_resumes_nothing(self, _closes) -> None:
        _closes.return_value = False
        with patch(f"{MODULE}.task_event_repository.answer", AsyncMock()) as kept:
            assert await resume_with_answer(_question(), "Use Tasks", "reply") is False

        kept.assert_not_awaited()
