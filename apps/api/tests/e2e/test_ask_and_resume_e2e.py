"""E2E: a tracked todo's run asks the user one question, waits, and its answer continues the same run.

Its schedule holds while the question is open; the answer (a reply in its chat, a reply in the
chat app it was sent to that the chat agent passes on, or connecting the integration it named)
continues the run that asked, on its own executor thread.

Real: the worker's run step and tasks, the todo's chat, the executor lock and stream on Redis,
both compiled graphs on the Postgres checkpointer, the waits table and the notifications
on real Postgres, the wait-met jobs read off the real ARQ queue. Substituted: both graphs' model
(scripted), the tool store, the memory engine and the WebSocket fan-out (recorded).

Not exercised: a real LLM (so not whether a real chat agent picks the right open item), a real
Composio connect callback (report_wait_met is called as the status writer calls it), the
Telegram transport (test_notify_pipeline_real covers the bot message), an ARQ worker process.
"""

from __future__ import annotations

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from arq.connections import ArqRedis
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agents.core.background.platform_chat import ProactiveMessage, post_to_platform_chat
from app.agents.prompts.wait_prompts import QUESTION_ANSWERED_LEAD
from app.constants.chat import ConversationSource
from app.constants.notifications import ProactiveMessageClass
from app.constants.todos import TodoWakeKind
from app.constants.waits import (
    QUESTION_ANSWERED_TRIGGER,
    WaitCondition,
    WaiterKind,
)
from app.db.repositories.todos import todo_repository
from app.db.repositories.waits import wait_repository
from app.models.conversation_log_models import Reply, TodoWoke, WorkFinished, WorkOutcome
from app.models.conversation_send_models import SendMessageRequest
from app.models.tell_models import AskedWhere, QuestionAsk, Tell
from app.models.timeline_models import done
from app.models.user_models import AuthenticatedUser
from app.models.wait_models import WaitDocument
from app.models.workflow_models import TriggerType
from app.services.bot_service import BotService
from app.services.conversation.send import submit_message
from app.services.delivery.chat_channel import ChatChannel
from app.services.wait_service import report_wait_met
from app.utils.occurrence import occurrence_stamp
from app.utils.timezone import Timezone
from app.workers.tasks.ask_batch_tasks import deliver_ask_batch
from app.workers.tasks.tracked_todo_tasks import _execute_on_executor, execute_tracked_todo
from app.workers.tasks.wait_tasks import resume_waiter
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import ToolCall, call
from tests.e2e._harness.step_stack import OpenStack, Stack, replayed
from tests.e2e.test_tracked_todo_chat_e2e import (
    NARRATED,
    _chat_of,
    _follow_up,
    _new_due_tracked_todo,
    _paid,
    executor_run,
)

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.usefixtures("offline_todo_seams"),
]

QUESTION = "Share the Hospitality Program Tasks database with GAIA, or tell me which one to use?"
ANSWER = "Shared it. It is the one called Hospitality Program Tasks."
SYNCED = "Synced 14 tasks from Hospitality Program Tasks."
ASKED_ALOUD = "Can you share the Hospitality Program Tasks database with me, or name the right one?"
OTHER_QUESTION = "Which calendar should the standups go on, work or personal?"
TELEGRAM_CHAT = ChatChannel(ConversationSource.TELEGRAM, "tg-ask-1")
PASSED_ON = "Passed that on."


def _answer_item(text: str) -> ToolCall:
    """Script the chat agent's answer to an open item; its item_id is filled once the question exists."""
    return call(
        "answer_open_item",
        {"item_id": "", "user_words": text, "anchor": "follows", "sure": "yes"},
        call_id="tc_answer",
    )


def _aim_answer(stack: Stack, at: int, item_id: str) -> None:
    """Point the scripted answer at the open item the chat agent was shown."""
    scripted = stack.comms_model.responses[at]
    assert isinstance(scripted, AIMessage)
    scripted.tool_calls[0]["args"]["item_id"] = item_id


def _ask(question: str = QUESTION, **args: Any) -> Any:
    return call(
        "ask_user",
        {"so_far": "", "question": question, "about": "Notion", **args},
        call_id="tc_ask",
    )


@contextmanager
def _told_in_telegram() -> Generator[None]:
    """Make Telegram the user's chat app, so a question is sent there and a reply there answers it."""
    with (
        patch("app.services.hil.notify.unwatched_place", AsyncMock(return_value=TELEGRAM_CHAT)),
        patch(
            "app.workers.tasks.ask_batch_tasks.resolve_proactive_target",
            AsyncMock(return_value=TELEGRAM_CHAT),
        ),
    ):
        yield


async def _tell_the_asks(owner: AuthenticatedUser) -> list[Tell]:
    """Run the user's ask batch, as the job the questions queued does; return what it handed to be written."""
    with patch("app.workers.tasks.ask_batch_tasks.tell_user", AsyncMock()) as told:
        await deliver_ask_batch({"job_id": f"batch-{uuid4().hex[:8]}"}, owner.user_id)
    return [call.args[0] for call in told.await_args_list]


async def _reply_in_telegram(owner: AuthenticatedUser, text: str) -> str:
    """Deliver the open questions to the user's Telegram DM, then send text there; return the DM's id.

    Each question is posted by post_to_platform_chat, the call the Telegram notification channel
    makes, so the DM's log holds it as the user saw it; only the notification routing is skipped.
    """
    for question in await _questions(owner.user_id):
        await post_to_platform_chat(
            user=owner,
            channel=TELEGRAM_CHAT,
            message=ProactiveMessage(
                notice_id=f"notice:{question.id}",
                text=question.subject_name,
                origin="question",
                message_class=ProactiveMessageClass.USER_TRIGGERED,
            ),
        )
    conversation_id = await BotService.get_or_create_session(
        platform=TELEGRAM_CHAT.source.value,
        platform_user_id=TELEGRAM_CHAT.platform_user_id,
        channel_id=None,
        user=owner,
        is_dm=True,
    )
    body = SendMessageRequest(message_id=str(uuid4()), text=text)
    await submit_message(conversation_id, owner, body, ConversationSource.TELEGRAM)
    await drain_background_runs()
    return conversation_id


async def _bot_says(conversation_id: str, user_id: str) -> list[str]:
    return [e.text for e in await replayed(conversation_id, user_id) if isinstance(e, Reply)]


async def _questions(user_id: str) -> list[WaitDocument]:
    return await wait_repository.find_open(user_id, WaitCondition.QUESTION_ANSWERED)


async def _asked(stack: Stack, user_id: str) -> list[WaitDocument]:
    """Return the questions the run just left open, failing with what its tools told it when it left none."""
    questions = await _questions(user_id)
    told = [
        f"{m.name}: {m.content}"
        for m in (stack.executor_model.last_chat_messages or [])
        if isinstance(m, ToolMessage)
    ]
    assert questions, f"the run left no question open; its tools said {told}"
    return questions


async def _finished_work(conversation_id: str, user_id: str) -> list[WorkFinished]:
    return [e for e in await replayed(conversation_id, user_id) if isinstance(e, WorkFinished)]


def _prompt_answering(log: Sequence[Sequence[BaseMessage]]) -> Sequence[BaseMessage]:
    """Return the first model call whose prompt carries the answer to the run's question, as a turn of its own."""
    for messages in log:
        if any(
            isinstance(m, HumanMessage) and QUESTION_ANSWERED_LEAD in str(m.content)
            for m in messages
        ):
            return messages
    raise AssertionError("no model call was handed the answer")


def _asked_in(messages: Sequence[BaseMessage]) -> bool:
    """Return whether the prompt still holds the run's own ask_user call: the same thread, continued."""
    return any(
        isinstance(m, AIMessage) and any(c["name"] == "ask_user" for c in m.tool_calls)
        for m in messages
    )


async def _jobs(pool: ArqRedis, function: str) -> list[tuple[Any, ...]]:
    return [tuple(job.args) for job in await pool.queued_jobs() if job.function == function]


class TestATodoRunThatAsksWaitsForTheAnswer:
    async def test_the_users_reply_continues_the_same_run_which_then_finishes(
        self,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
        pg_engine: AsyncEngine,
        worker_pool: ArqRedis,
    ) -> None:
        due = datetime.now(UTC)
        todo_id = await _new_due_tracked_todo(owner, due)
        comms = [
            ASKED_ALOUD,
            _answer_item(ANSWER),
            PASSED_ON,
            NARRATED,
        ]

        async with open_stack(
            executor=[_ask(), *executor_run(SYNCED)], comms=comms, replays=False
        ) as stack:
            with _paid():
                first = await execute_tracked_todo({}, todo_id, scheduled_for=occurrence_stamp(due))
            told = await _tell_the_asks(owner)
            conversation_id = (await _chat_of(pg_engine, todo_id))["conversation_id"]
            asked = await _finished_work(conversation_id, owner.user_id)
            questions = await _asked(stack, owner.user_id)
            threads_when_asked = await stack.threads_of(conversation_id)
            model_calls_when_asked = len(stack.executor_model.chat_messages_log)

            # Its next scheduled fire finds the question open: nothing runs.
            todo = await todo_repository.get_by_id(todo_id)
            assert todo is not None and todo.scheduled_at is not None
            with _paid():
                held = await execute_tracked_todo(
                    {}, todo_id, scheduled_for=occurrence_stamp(todo.scheduled_at)
                )
            model_calls_while_held = len(stack.executor_model.chat_messages_log)

            _aim_answer(stack, 1, questions[0].id)
            await _follow_up(conversation_id, owner, ANSWER)
            (wake,) = [
                job
                for job in await _jobs(worker_pool, "execute_tracked_todo")
                if len(job) > 1
                and getattr(job[1], "trigger_name", None) == QUESTION_ANSWERED_TRIGGER
            ]
            with _paid():
                await execute_tracked_todo({}, *wake)
            await drain_background_runs()
            threads_after = await stack.threads_of(conversation_id)

        assert first == f"success:{todo_id}"
        # The run ended waiting on its question, which is its report.
        (waiting,) = asked
        assert (waiting.outcome, waiting.report, waiting.awaits_decision) == (
            WorkOutcome.DONE,
            QUESTION,
            True,
        )
        (question,) = questions
        assert (question.waiter, question.waiter_id, question.subject_id) == (
            WaiterKind.TODO,
            todo_id,
            conversation_id,
        )
        # The question is queued for the user's ask batch, which tells it once.
        (batch,) = told
        assert batch.facts == (QuestionAsk(question=QUESTION, answered=AskedWhere.IN_GAIA),)
        assert held == f"asking:{todo_id}"
        assert model_calls_while_held == model_calls_when_asked

        # The answer continued the run that asked: same thread, its ask_user call in the prompt.
        answering = _prompt_answering(stack.executor_model.chat_messages_log)
        assert _asked_in(answering)
        assert ANSWER in " ".join(str(m.content) for m in answering)
        executor_thread = f"executor_{conversation_id}"
        assert threads_after[executor_thread] == threads_when_asked[executor_thread]
        # And it finished, the question closed.
        finished = await _finished_work(conversation_id, owner.user_id)
        assert [(w.outcome, w.report) for w in finished][-1] == (WorkOutcome.DONE, SYNCED)
        assert await _questions(owner.user_id) == []


class TestConnectingTheIntegrationContinuesTheRun:
    async def test_the_connect_event_answers_the_question_in_the_parked_thread(
        self,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
        pg_engine: AsyncEngine,
        worker_pool: ArqRedis,
    ) -> None:
        todo_id = await _new_due_tracked_todo(owner, datetime.now(UTC))
        doc = await todo_repository.get_by_id(todo_id)
        assert doc is not None

        async with open_stack(
            executor=[_ask(resume_when_connected="notion"), *executor_run(SYNCED)],
            comms=[ASKED_ALOUD, NARRATED],
            replays=False,
        ) as stack:
            with _paid():
                await _execute_on_executor(doc, user_data=owner, user_tz=Timezone.utc())
            conversation_id = (await _chat_of(pg_engine, todo_id))["conversation_id"]
            threads_when_asked = await stack.threads_of(conversation_id)
            await _asked(stack, owner.user_id)

            # Connecting Notion reports the wait met, as the integration status writer does.
            await report_wait_met(owner.user_id, WaitCondition.INTEGRATION_CONNECTED, "notion")
            (resume,) = await _jobs(worker_pool, "resume_waiter")
            resumed = await resume_waiter({"job_id": "job-resume"}, *resume)
            (wake,) = await _jobs(worker_pool, "execute_tracked_todo")
            with _paid():
                ran = await execute_tracked_todo({}, *wake)
            await drain_background_runs()
            threads_after = await stack.threads_of(conversation_id)

        assert resumed == done(
            condition=WaitCondition.INTEGRATION_CONNECTED.value, waiter="todo", waited_minutes=0
        )
        assert wake[0] == todo_id and wake[1].trigger_name == QUESTION_ANSWERED_TRIGGER
        assert ran == f"success:{todo_id}"
        answering = _prompt_answering(stack.executor_model.chat_messages_log)
        assert _asked_in(answering)
        assert "The user just connected Notion." in " ".join(str(m.content) for m in answering)
        executor_thread = f"executor_{conversation_id}"
        assert threads_after[executor_thread] == threads_when_asked[executor_thread]
        shown = await replayed(conversation_id, owner.user_id)
        woke = [e.run for e in shown if isinstance(e, TodoWoke)]
        assert [(w.wake.kind, w.trigger_type) for w in woke][-1] == (
            TodoWakeKind.TRIGGER,
            TriggerType.TODO_TRIGGER,
        )
        finished = await _finished_work(conversation_id, owner.user_id)
        assert [(w.outcome, w.report) for w in finished][-1] == (WorkOutcome.DONE, SYNCED)
        assert await _questions(owner.user_id) == []
        assert await wait_repository.count_for_user(owner.user_id) == 0


class TestAReplyInTheChatAppContinuesTheRun:
    async def test_the_chat_agent_passes_a_reply_on_to_the_run_that_asked(
        self,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
        pg_engine: AsyncEngine,
        worker_pool: ArqRedis,
    ) -> None:
        todo_id = await _new_due_tracked_todo(owner, datetime.now(UTC))
        doc = await todo_repository.get_by_id(todo_id)
        assert doc is not None

        async with open_stack(
            executor=[_ask(), *executor_run(SYNCED)],
            comms=[ASKED_ALOUD, _answer_item(ANSWER), PASSED_ON, NARRATED],
            replays=False,
        ) as stack:
            with _paid(), _told_in_telegram():
                await _execute_on_executor(doc, user_data=owner, user_tz=Timezone.utc())
                await _tell_the_asks(owner)
            conversation_id = (await _chat_of(pg_engine, todo_id))["conversation_id"]
            threads_when_asked = await stack.threads_of(conversation_id)
            (question,) = await _questions(owner.user_id)
            _aim_answer(stack, 1, question.id)

            telegram = await _reply_in_telegram(owner, ANSWER)
            (wake,) = await _jobs(worker_pool, "execute_tracked_todo")
            with _paid():
                ran = await execute_tracked_todo({}, *wake)
            await drain_background_runs()
            threads_after = await stack.threads_of(conversation_id)

        assert await _bot_says(telegram, owner.user_id) == [PASSED_ON]
        assert wake[0] == todo_id and wake[1].trigger_name == QUESTION_ANSWERED_TRIGGER
        assert ran == f"success:{todo_id}"
        answering = _prompt_answering(stack.executor_model.chat_messages_log)
        assert _asked_in(answering)
        assert ANSWER in " ".join(str(m.content) for m in answering)
        executor_thread = f"executor_{conversation_id}"
        assert threads_after[executor_thread] == threads_when_asked[executor_thread]
        finished = await _finished_work(conversation_id, owner.user_id)
        assert [(w.outcome, w.report) for w in finished][-1] == (WorkOutcome.DONE, SYNCED)
        assert await _questions(owner.user_id) == []

    async def test_with_two_open_questions_the_answer_reaches_the_one_the_agent_named(
        self,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
        pg_engine: AsyncEngine,
        worker_pool: ArqRedis,
    ) -> None:
        first_id = await _new_due_tracked_todo(owner, datetime.now(UTC))
        second_id = await _new_due_tracked_todo(owner, datetime.now(UTC))

        async with open_stack(
            executor=[_ask(), _ask(OTHER_QUESTION), *executor_run(SYNCED)],
            comms=[ASKED_ALOUD, ASKED_ALOUD, _answer_item("the work one"), PASSED_ON, NARRATED],
            # Seen once: the answered run asked its question again. Started over, a script hides why.
            replays=False,
        ) as stack:
            with _paid(), _told_in_telegram():
                for todo_id in (first_id, second_id):
                    doc = await todo_repository.get_by_id(todo_id)
                    assert doc is not None
                    await _execute_on_executor(doc, user_data=owner, user_tz=Timezone.utc())
                await _tell_the_asks(owner)
            asked = {q.waiter_id: q.id for q in await _questions(owner.user_id)}
            _aim_answer(stack, 2, asked[second_id])

            telegram = await _reply_in_telegram(owner, "the work one")
            (wake,) = await _jobs(worker_pool, "execute_tracked_todo")
            with _paid():
                ran = await execute_tracked_todo({}, *wake)
            await drain_background_runs()

        assert await _bot_says(telegram, owner.user_id) == [PASSED_ON]
        assert wake[0] == second_id
        assert wake[1].payload["answer"] == "the work one"
        assert ran == f"success:{second_id}"
        (still_open,) = await _questions(owner.user_id)
        assert (still_open.waiter_id, still_open.subject_name) == (first_id, QUESTION)
