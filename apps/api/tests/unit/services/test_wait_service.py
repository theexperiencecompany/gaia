"""Who a run's ask keeps waiting, and queueing every waiter once the condition is met."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import time_machine

from app.constants.log_tags import LogTag
from app.constants.waits import RESUME_WAITER_TASK, WaitCondition, WaiterKind
from app.models.agent_config import AgentConfigurableView
from app.models.wait_models import WaitDocument, WaitKey, WaitUpdate
from app.services.wait_service import (
    ask_question,
    close_question,
    open_question_of,
    report_wait_met,
    take_question,
    take_question_of,
    wait_for_user,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.agents import QuestionAnswered, QuestionAsked

MODULE = "app.services.wait_service"
USER = "6812f0b3c9a14e2b7d5a91cc"
CONNECTED = WaitCondition.INTEGRATION_CONNECTED


def _wait(waiter: WaiterKind, waiter_id: str, wait_id: str) -> WaitDocument:
    return WaitDocument(
        id=wait_id,
        user_id=USER,
        condition=CONNECTED,
        subject_id="gmail",
        subject_name="Gmail",
        waiter=waiter,
        waiter_id=waiter_id,
        stream_id="stream-1",
        created_at=datetime(2026, 11, 10, 9, 0, tzinfo=UTC),
    )


class TestWaitForUser:
    @pytest.mark.parametrize(
        ("run", "waiter", "waiter_id"),
        [
            (
                AgentConfigurableView(conversation_id="conv-1", execution_mode="interactive"),
                WaiterKind.CHAT,
                "conv-1",
            ),
            # The user talking about a todo in chat is still the chat waiting.
            (
                AgentConfigurableView(
                    conversation_id="conv-1", active_todo_id="todo-1", execution_mode="interactive"
                ),
                WaiterKind.CHAT,
                "conv-1",
            ),
            (
                AgentConfigurableView(
                    conversation_id="todo-conv",
                    active_todo_id="todo-1",
                    execution_mode="background",
                ),
                WaiterKind.TODO,
                "todo-1",
            ),
            (
                AgentConfigurableView(
                    conversation_id="wf-conv", workflow_id="wf-1", execution_mode="background"
                ),
                WaiterKind.WORKFLOW,
                "wf-1",
            ),
        ],
        ids=["chat", "chat-about-a-todo", "todo-run", "workflow-run"],
    )
    async def test_the_run_keeps_the_waiter_it_speaks_for(
        self, run: AgentConfigurableView, waiter: WaiterKind, waiter_id: str
    ) -> None:
        run = run.model_copy(update={"stream_id": "stream-1"})
        with patch(f"{MODULE}.wait_repository.keep", AsyncMock()) as keep:
            await wait_for_user(run, USER, CONNECTED, "gmail", "Gmail")

        keep.assert_awaited_once_with(
            WaitKey(
                user_id=USER,
                condition=CONNECTED,
                subject_id="gmail",
                waiter=waiter,
                waiter_id=waiter_id,
            ),
            WaitUpdate(subject_name="Gmail", stream_id="stream-1"),
        )

    @pytest.mark.parametrize(
        "run",
        [
            AgentConfigurableView(conversation_id="bg-conv", execution_mode="background"),
            AgentConfigurableView(conversation_id=None, execution_mode="interactive"),
        ],
        ids=["background-run-for-nobody", "no-conversation"],
    )
    async def test_a_run_speaking_for_nobody_keeps_nothing(
        self, run: AgentConfigurableView
    ) -> None:
        with patch(f"{MODULE}.wait_repository.keep", AsyncMock()) as keep:
            await wait_for_user(run, USER, CONNECTED, "gmail", "Gmail")

        keep.assert_not_awaited()


class TestReportWaitMet:
    async def test_each_waiter_gets_its_own_resume_job_naming_its_wait(self) -> None:
        waits = [_wait(WaiterKind.CHAT, "conv-1", "w1"), _wait(WaiterKind.TODO, "todo-1", "w2")]
        pool = MagicMock()
        with (
            patch(f"{MODULE}.wait_repository.find_met", AsyncMock(return_value=waits)) as find,
            patch(f"{MODULE}.RedisPoolManager.get_pool", AsyncMock(return_value=pool)),
            patch(f"{MODULE}.enqueue_worker_job", AsyncMock()) as enqueue,
        ):
            await report_wait_met(USER, CONNECTED, "gmail")

        find.assert_awaited_once_with(USER, CONNECTED, "gmail")
        assert [call.args for call in enqueue.await_args_list] == [
            (pool, RESUME_WAITER_TASK, USER, "w1"),
            (pool, RESUME_WAITER_TASK, USER, "w2"),
        ]

    async def test_a_condition_nobody_waited_on_queues_nothing(self) -> None:
        with (
            patch(f"{MODULE}.wait_repository.find_met", AsyncMock(return_value=[])),
            patch(f"{MODULE}.enqueue_worker_job", AsyncMock()) as enqueue,
        ):
            await report_wait_met(USER, CONNECTED, "gmail")

        enqueue.assert_not_awaited()

    async def test_a_failure_is_logged_and_never_fails_the_change_that_met_it(self) -> None:
        with (
            patch(
                f"{MODULE}.wait_repository.find_met",
                AsyncMock(side_effect=ConnectionError("mongo down")),
            ),
            patch(f"{MODULE}.log") as log,
        ):
            await report_wait_met(USER, CONNECTED, "gmail")

        log.error.assert_called_once_with(
            f"{LogTag.AGENT} Failed to queue the waiters on a met condition",
            condition="integration_connected",
            subject_id="gmail",
            error="mongo down",
            error_type="ConnectionError",
        )


QUESTION = WaitCondition.QUESTION_ANSWERED
TODO_RUN = AgentConfigurableView(
    conversation_id="todo-chat",
    active_todo_id="todo-1",
    execution_mode="background",
    stream_id="stream-1",
)


def _question(wait_id: str, asked_at: datetime) -> WaitDocument:
    return WaitDocument(
        id=wait_id,
        user_id=USER,
        condition=QUESTION,
        subject_id="todo-chat",
        subject_name="Which database?",
        waiter=WaiterKind.TODO,
        waiter_id="todo-1",
        created_at=asked_at,
    )


class TestAQuestion:
    async def test_asking_keeps_the_runs_owner_waiting_in_its_chat(self) -> None:
        with (
            patch(f"{MODULE}.wait_repository.keep", AsyncMock()) as keep,
            patch(f"{MODULE}.capture") as capture,
        ):
            asked_in = await ask_question(TODO_RUN, USER, "Which database?")

        assert asked_in == "todo-chat"
        keep.assert_awaited_once_with(
            WaitKey(
                user_id=USER,
                condition=QUESTION,
                subject_id="todo-chat",
                waiter=WaiterKind.TODO,
                waiter_id="todo-1",
            ),
            WaitUpdate(subject_name="Which database?", stream_id="stream-1"),
        )
        capture.assert_called_once_with(UserId(USER), QuestionAsked(waiter="todo"))

    async def test_a_run_speaking_for_nobody_cannot_ask(self) -> None:
        nobody = AgentConfigurableView(conversation_id="bg-conv", execution_mode="background")
        with patch(f"{MODULE}.wait_repository.keep", AsyncMock()) as keep:
            assert await ask_question(nobody, USER, "Which database?") is None

        keep.assert_not_awaited()

    @time_machine.travel(datetime(2026, 12, 4, 12, 0, tzinfo=UTC), tick=False)
    async def test_the_reply_closes_the_newest_question_and_says_how_long_it_waited(self) -> None:
        older = _question("w-old", datetime(2026, 12, 3, 12, 0, tzinfo=UTC))
        newer = _question("w-new", datetime(2026, 12, 4, 11, 29, 30, tzinfo=UTC))
        with (
            patch(
                f"{MODULE}.wait_repository.find_met", AsyncMock(return_value=[older, newer])
            ) as find,
            patch(f"{MODULE}.wait_repository.take", AsyncMock(side_effect=[older, newer])) as take,
            patch(f"{MODULE}.capture") as capture,
        ):
            closed = await take_question(USER, "todo-chat")

        assert closed == newer
        find.assert_awaited_once_with(USER, QUESTION, "todo-chat")
        assert [c.args for c in take.await_args_list] == [("w-old",), ("w-new",)]
        assert {c.kwargs["user_id"] for c in take.await_args_list} == {USER}
        capture.assert_called_once_with(
            UserId(USER), QuestionAnswered(via="reply", waiter="todo", waited_minutes=30)
        )

    @time_machine.travel(datetime(2026, 12, 4, 12, 0, tzinfo=UTC), tick=False)
    async def test_the_event_a_question_waited_on_closes_it_once(self) -> None:
        asked = _question("w1", datetime(2026, 12, 4, 11, 0, tzinfo=UTC))
        with (
            patch(f"{MODULE}.wait_repository.take", AsyncMock(return_value=asked)) as take,
            patch(f"{MODULE}.capture") as capture,
        ):
            assert await close_question(asked, "event") is True

        take.assert_awaited_once_with("w1", user_id=USER)
        capture.assert_called_once_with(
            UserId(USER), QuestionAnswered(via="event", waiter="todo", waited_minutes=60)
        )

    async def test_a_waiters_open_question_is_read_and_closed_by_its_waiter(self) -> None:
        asked = _question("w1", datetime(2026, 12, 4, 11, 0, tzinfo=UTC))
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

    async def test_a_waiter_with_no_question_open_reads_none(self) -> None:
        with patch(f"{MODULE}.wait_repository.find_waiting", AsyncMock(return_value=[])):
            assert await open_question_of(USER, WaiterKind.TODO, "todo-1") is None

    async def test_a_question_another_taker_closed_first_counts_once(self) -> None:
        asked = _question("w1", datetime(2026, 12, 4, 11, 30, tzinfo=UTC))
        with (
            patch(f"{MODULE}.wait_repository.take", AsyncMock(return_value=None)),
            patch(f"{MODULE}.capture") as capture,
        ):
            assert await close_question(asked, "event") is False

        capture.assert_not_called()
