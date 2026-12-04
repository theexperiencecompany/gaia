"""E2E: a tracked todo's run asks the user one question, waits, and its answer continues the same run.

Prod: a Notion 404 was retried daily for 36 days (todos 059955e4, e8d3e702), and 27 of 44
"blocked" runs needed the user. A run now asks once, its schedule holds while the question
is open, and the answer (the user's reply, or connecting the integration it named) continues
the run that asked, on its own executor thread.

Real: the worker's run step and tasks, the todo's chat, the executor lock and stream on Redis,
both compiled graphs on the Postgres checkpointer, the waits collection and the notifications
on real Mongo, the wait-met jobs read off the real ARQ queue. Substituted: both graphs' model
(scripted), the tool store, the memory engine and the WebSocket fan-out (recorded).

Not exercised: a real LLM, a real Composio connect callback (report_wait_met is called as the
integration status writer calls it), an ARQ worker process (queued jobs are run by the test).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from arq.connections import ArqRedis
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from motor.motor_asyncio import AsyncIOMotorDatabase
import pytest

from app.agents.prompts.wait_prompts import QUESTION_ANSWERED_LEAD
from app.constants.todos import TodoWakeKind
from app.constants.waits import WAIT_MET_TRIGGER, WaitCondition, WaiterKind
from app.db.repositories.todos import todo_repository
from app.models.conversation_log_models import TodoWoke, WorkFinished, WorkOutcome
from app.models.user_models import AuthenticatedUser
from app.models.workflow_models import TriggerType
from app.services.wait_service import report_wait_met
from app.utils.occurrence import occurrence_stamp
from app.utils.timezone import Timezone
from app.workers.tasks.tracked_todo_tasks import _execute_on_executor, execute_tracked_todo
from app.workers.tasks.wait_tasks import resume_waiter
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import call
from tests.e2e._harness.step_stack import OpenStack, replayed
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
    pytest.mark.usefixtures("conversation_indexes", "offline_todo_seams", "mongo_db"),
]

QUESTION = "Share the Hospitality Program Tasks database with GAIA, or tell me which one to use?"
ANSWER = "Shared it. It is the one called Hospitality Program Tasks."
SYNCED = "Synced 14 tasks from Hospitality Program Tasks."
ASKED_ALOUD = "Can you share the Hospitality Program Tasks database with me, or name the right one?"


def _ask(**args: Any) -> Any:
    return call("ask_user", {"question": QUESTION, **args}, call_id="tc_ask")


async def _questions(mongo_db: AsyncIOMotorDatabase, user_id: str) -> list[dict[str, Any]]:
    return (
        await mongo_db["waits"]
        .find({"user_id": user_id, "condition": WaitCondition.QUESTION_ANSWERED.value})
        .to_list(None)
    )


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
        mongo_db: AsyncIOMotorDatabase,
        worker_pool: ArqRedis,
    ) -> None:
        due = datetime.now(UTC)
        todo_id = await _new_due_tracked_todo(owner, due)
        comms = [
            ASKED_ALOUD,
            # The reply is #6: the run's wake, work, finish, write-up and its settle come first.
            call("call_executor", {"task": ANSWER, "for_messages": [6]}, call_id="tc_exec"),
            "On it.",
            NARRATED,
        ]

        async with open_stack(executor=[_ask(), *executor_run(SYNCED)], comms=comms) as stack:
            with _paid():
                first = await execute_tracked_todo({}, todo_id, scheduled_for=occurrence_stamp(due))
            conversation_id = (await _chat_of(mongo_db, todo_id))["conversation_id"]
            asked = await _finished_work(conversation_id, owner.user_id)
            questions = await _questions(mongo_db, owner.user_id)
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

            await _follow_up(conversation_id, owner, ANSWER)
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
        assert (question["waiter"], question["waiter_id"], question["subject_id"]) == (
            WaiterKind.TODO.value,
            todo_id,
            conversation_id,
        )
        # The question reached the user once, on the approvals' path (in the app here).
        (note,) = await mongo_db["notifications"].find({"user_id": owner.user_id}).to_list(None)
        assert QUESTION in str(note)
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
        assert await _questions(mongo_db, owner.user_id) == []


class TestConnectingTheIntegrationContinuesTheRun:
    async def test_the_connect_event_answers_the_question_in_the_parked_thread(
        self,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
        mongo_db: AsyncIOMotorDatabase,
        worker_pool: ArqRedis,
    ) -> None:
        todo_id = await _new_due_tracked_todo(owner, datetime.now(UTC))
        doc = await todo_repository.get_by_id(todo_id)
        assert doc is not None

        async with open_stack(
            executor=[_ask(resume_when_connected="notion"), *executor_run(SYNCED)],
            comms=[ASKED_ALOUD, NARRATED],
        ) as stack:
            with _paid():
                await _execute_on_executor(doc, user_data=owner, user_tz=Timezone.utc())
            conversation_id = (await _chat_of(mongo_db, todo_id))["conversation_id"]
            threads_when_asked = await stack.threads_of(conversation_id)

            # Connecting Notion reports the wait met, as the integration status writer does.
            await report_wait_met(owner.user_id, WaitCondition.INTEGRATION_CONNECTED, "notion")
            (resume,) = await _jobs(worker_pool, "resume_waiter")
            resumed = await resume_waiter({"job_id": "job-resume"}, *resume)
            (wake,) = await _jobs(worker_pool, "execute_tracked_todo")
            with _paid():
                ran = await execute_tracked_todo({}, *wake)
            await drain_background_runs()
            threads_after = await stack.threads_of(conversation_id)

        assert resumed == f"resume_waiter todo:{todo_id}"
        assert wake[0] == todo_id and wake[1].trigger_name == WAIT_MET_TRIGGER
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
        assert await _questions(mongo_db, owner.user_id) == []
        assert await mongo_db["waits"].count_documents({"user_id": owner.user_id}) == 0
