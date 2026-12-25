"""E2E: a task's run asks the user one question, waits, and its answer continues the same run.

The answer (a reply in its chat, a reply in the chat app it was sent to that the chat agent
passes on, or connecting the integration it named) continues the run that asked, on its own thread.

Real: the engine's start and the worker's run job, the task's chat, the executor lock on Redis,
both compiled graphs on the Postgres checkpointer, the waits and task events. Substituted: both
graphs' model (scripted), the tool store, the memory engine and the WebSocket fan-out.

Not exercised: a real LLM, a real Composio connect callback (report_wait_met is called as the
status writer calls it), the Telegram transport, an ARQ worker process.
"""

from __future__ import annotations

from collections.abc import Generator, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from arq.connections import ArqRedis
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
import pytest

from app.agents.core.background.platform_chat import ProactiveMessage, post_to_platform_chat
from app.agents.prompts.wait_prompts import QUESTION_ANSWERED_LEAD
from app.constants.chat import ConversationSource
from app.constants.notifications import ProactiveMessageClass
from app.constants.tasks import TaskAssignee
from app.constants.waits import WaitCondition, WaiterKind
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.waits import wait_repository
from app.models.conversation_log_models import Reply, WorkFinished, WorkOutcome
from app.models.conversation_send_models import SendMessageRequest
from app.models.tell_models import AskedWhere, QuestionAsk, Tell
from app.models.user_models import AuthenticatedUser
from app.models.wait_models import WaitDocument
from app.schemas.tasks import ScheduleTriggerInput, TaskCreateRequest
from app.services.bot_service import BotService
from app.services.conversation.send import submit_message
from app.services.delivery.chat_channel import ChatChannel
from app.services.tasks.engine import checks
from app.services.tasks.engine.starting import run_now, start_due
from app.services.tasks.making import make_task
from app.services.wait_service import report_wait_met
from app.workers.tasks.ask_batch_tasks import deliver_ask_batch
from app.workers.tasks.task_run_tasks import execute_task_run
from app.workers.tasks.wait_tasks import resume_waiter
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import ToolCall, call
from tests.e2e._harness.scripts import executor_run
from tests.e2e._harness.step_stack import OpenStack, Stack, entries_of, replayed

QUESTION = "Share the Hospitality Program Tasks database with GAIA, or tell me which one to use?"
ANSWER = "Shared it. It is the one called Hospitality Program Tasks."
SYNCED = "Synced 14 tasks from Hospitality Program Tasks."
ASKED_ALOUD = "Can you share the Hospitality Program Tasks database with me, or name the right one?"
OTHER_QUESTION = "Which calendar should the standups go on, work or personal?"
TELEGRAM_CHAT = ChatChannel(ConversationSource.TELEGRAM, "tg-ask-1")
PASSED_ON = "Passed that on."
NARRATED = "Your tasks are synced."


@pytest.fixture
def paying() -> Iterator[None]:
    """Make the owner someone a run may start for; billing and activity have their own tests."""
    with (
        patch.object(checks, "is_paid", AsyncMock(return_value=True)),
        patch.object(checks, "_is_onboarded", AsyncMock(return_value=True)),
        patch.object(checks, "enforce_cost_budget", AsyncMock()),
        patch("app.services.tasks.engine.telling.is_paid", AsyncMock(return_value=True)),
    ):
        yield


pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("paying", "pg_engine", "worker_pool")]


async def _daily_task(owner: AuthenticatedUser) -> str:
    task = await make_task(
        owner.user_id,
        TaskCreateRequest(
            title="Sync the program tasks",
            assignee=TaskAssignee.GAIA,
            triggers=[ScheduleTriggerInput(cron="0 9 * * *")],
        ),
        "UTC",
    )
    return task.id


async def _run(owner: AuthenticatedUser, task_id: str) -> str:
    """Press Run now and let a worker carry it out; return the task's chat."""
    run = await run_now(owner.user_id, task_id, datetime.now(UTC))
    await execute_task_run({}, run.id)
    await drain_background_runs()
    chat = await conversation_repository.find_task_conversation_id(owner.user_id, task_id)
    assert chat is not None
    return chat


async def _run_what_is_due(task_id: str, now: datetime | None = None) -> str | None:
    """Run the engine's tick and the job it owes; None when the tick started nothing for the task."""
    await start_due(now or datetime.now(UTC))
    run = await task_run_repository.live(task_id)
    if run is None:
        return None
    ended = await execute_task_run({}, run.id)
    await drain_background_runs()
    return ended


async def _say(owner: AuthenticatedUser, chat: str, text: str, source: ConversationSource) -> None:
    body = SendMessageRequest(message_id=str(uuid4()), text=text)
    await submit_message(chat, owner, body, source)
    await drain_background_runs()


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
    return call("ask_user", {"question": question, "about": "Notion", **args}, call_id="tc_ask")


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
    """Post the open questions to the user's Telegram DM as its channel does, then reply; return the DM."""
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
    chat = await BotService.get_or_create_session(
        platform=TELEGRAM_CHAT.source.value,
        platform_user_id=TELEGRAM_CHAT.platform_user_id,
        channel_id=None,
        user=owner,
        is_dm=True,
    )
    await _say(owner, chat, text, ConversationSource.TELEGRAM)
    return chat


async def _bot_says(chat: str, user_id: str) -> list[str]:
    return [reply.text for reply in entries_of(await replayed(chat, user_id), Reply)]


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


async def _last_work(chat: str, user_id: str) -> tuple[WorkOutcome, str]:
    finished = entries_of(await replayed(chat, user_id), WorkFinished)[-1]
    return finished.outcome, finished.report


def _prompt_answering(log: Sequence[Sequence[BaseMessage]]) -> Sequence[BaseMessage]:
    """Return the first model call whose prompt carries the answer to the run's question, as a turn of its own."""
    for messages in log:
        if any(
            isinstance(m, HumanMessage) and QUESTION_ANSWERED_LEAD in str(m.content)
            for m in messages
        ):
            return messages
    raise AssertionError("no model call was handed the answer")


def _continued(stack: Stack, told: str) -> bool:
    """Whether the run that was told this still has its own ask_user call above it: the same thread."""
    answering = _prompt_answering(stack.executor_model.chat_messages_log)
    assert told in " ".join(str(m.content) for m in answering)
    return any(
        isinstance(m, AIMessage) and any(c["name"] == "ask_user" for c in m.tool_calls)
        for m in answering
    )


async def test_your_reply_continues_the_run_that_asked_and_it_finishes(
    open_stack: OpenStack, owner: AuthenticatedUser
) -> None:
    task_id = await _daily_task(owner)
    comms = [ASKED_ALOUD, _answer_item(ANSWER), PASSED_ON, NARRATED]

    async with open_stack(
        executor=[_ask(), *executor_run(SYNCED)], comms=comms, replays=False
    ) as stack:
        chat = await _run(owner, task_id)
        told = await _tell_the_asks(owner)
        asked = entries_of(await replayed(chat, owner.user_id), WorkFinished)
        (question,) = await _asked(stack, owner.user_id)
        threads = await stack.threads_of(chat)
        calls = len(stack.executor_model.chat_messages_log)

        # Its next repeat comes round with the question still open: the model is not called again.
        await _run_what_is_due(task_id, datetime.now(UTC) + timedelta(days=1))
        calls_while_open = len(stack.executor_model.chat_messages_log)

        _aim_answer(stack, 1, question.id)
        await _say(owner, chat, ANSWER, ConversationSource.WEB)
        ended = await _run_what_is_due(task_id)
        threads_after = await stack.threads_of(chat)

        assert _continued(stack, ANSWER)
    (waiting,) = asked
    assert (waiting.outcome, waiting.report, waiting.awaits_decision) == (
        WorkOutcome.DONE,
        QUESTION,
        True,
    )
    assert (question.waiter, question.waiter_id, question.subject_id) == (
        WaiterKind.TASK,
        task_id,
        chat,
    )
    (batch,) = told
    assert batch.facts == (QuestionAsk(question=QUESTION, answered=AskedWhere.IN_GAIA),)
    assert calls_while_open == calls
    assert ended == "success"
    assert threads_after[f"executor_{chat}"] == threads[f"executor_{chat}"]
    assert await _last_work(chat, owner.user_id) == (WorkOutcome.DONE, SYNCED)
    assert await _questions(owner.user_id) == []


async def test_connecting_the_app_it_named_answers_the_question(
    open_stack: OpenStack, owner: AuthenticatedUser, worker_pool: ArqRedis
) -> None:
    task_id = await _daily_task(owner)
    async with open_stack(
        executor=[_ask(resume_when_connected="notion"), *executor_run(SYNCED)],
        comms=[ASKED_ALOUD, NARRATED],
        replays=False,
    ) as stack:
        chat = await _run(owner, task_id)
        await _asked(stack, owner.user_id)
        # Connecting Notion reports the wait met, as the integration status writer does.
        await report_wait_met(owner.user_id, WaitCondition.INTEGRATION_CONNECTED, "notion")
        (resume,) = [
            tuple(job.args)
            for job in await worker_pool.queued_jobs()
            if job.function == "resume_waiter"
        ]
        resumed = await resume_waiter({"job_id": "job-resume"}, *resume)
        ended = await _run_what_is_due(task_id)
        assert _continued(stack, "The user just connected Notion.")

    assert (resumed, ended) == (f"resume_waiter task:{task_id}", "success")
    assert await _last_work(chat, owner.user_id) == (WorkOutcome.DONE, SYNCED)
    assert await wait_repository.count_for_user(owner.user_id) == 0


async def test_a_reply_in_telegram_reaches_the_run_that_asked(
    open_stack: OpenStack, owner: AuthenticatedUser
) -> None:
    task_id = await _daily_task(owner)
    async with open_stack(
        executor=[_ask(), *executor_run(SYNCED)],
        comms=[ASKED_ALOUD, _answer_item(ANSWER), PASSED_ON, NARRATED],
        replays=False,
    ) as stack:
        with _told_in_telegram():
            chat = await _run(owner, task_id)
            await _tell_the_asks(owner)
        (question,) = await _asked(stack, owner.user_id)
        _aim_answer(stack, 1, question.id)
        telegram = await _reply_in_telegram(owner, ANSWER)
        ended = await _run_what_is_due(task_id)
        assert _continued(stack, ANSWER)

    assert await _bot_says(telegram, owner.user_id) == [PASSED_ON]
    assert ended == "success"
    assert await _last_work(chat, owner.user_id) == (WorkOutcome.DONE, SYNCED)


async def test_with_two_open_questions_the_answer_reaches_only_the_task_it_names(
    open_stack: OpenStack, owner: AuthenticatedUser
) -> None:
    first, second = await _daily_task(owner), await _daily_task(owner)
    async with open_stack(
        executor=[_ask(), _ask(OTHER_QUESTION), *executor_run(SYNCED)],
        comms=[ASKED_ALOUD, ASKED_ALOUD, _answer_item("the work one"), PASSED_ON, NARRATED],
        # Seen once: the answered run asked its question again. Started over, a script hides why.
        replays=False,
    ) as stack:
        with _told_in_telegram():
            await _run(owner, first)
            await _run(owner, second)
            await _tell_the_asks(owner)
        asked = {question.waiter_id: question.id for question in await _questions(owner.user_id)}
        _aim_answer(stack, 2, asked[second])
        await _reply_in_telegram(owner, "the work one")
        ended = await _run_what_is_due(second)
        assert _continued(stack, "the work one")

    assert ended == "success"
    assert await task_run_repository.live(first) is None
    (still_open,) = await _questions(owner.user_id)
    assert (still_open.waiter_id, still_open.subject_name) == (first, QUESTION)
