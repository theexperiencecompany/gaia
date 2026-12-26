"""The one way GAIA asks the user something: a question (ask_user), kept as a wait of the run's owner.

A question is open in the conversation it was asked in until it is answered, its owner
starts a new run, or QUESTION_TTL passes. An answer given anywhere but the asking chat (a
reply in the bot chat it was sent to, the event it waited on) resumes its owner's run here,
on the thread that asked.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Literal

from app.agents.prompts.wait_prompts import question_answered_brief
from app.constants.todos import EXECUTE_TRACKED_TODO_TASK
from app.constants.waits import (
    QUESTION_ANSWERED_TRIGGER,
    WAIT_MET_CONTEXT_KEY,
    WaitCondition,
    WaiterKind,
)
from app.db.repositories.waits import wait_repository
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.agent_config import AgentConfigurableView
from app.models.trigger_subscription_models import TriggerOrigin
from app.models.typed_answer import TypedAnswer
from app.models.user_models import AuthenticatedUser
from app.models.wait_models import QuestionAnsweredPayload, WaitDocument, WaitKey, WaitUpdate
from app.services.analytics_service import capture
from app.services.wait_service import waiter_of
from app.services.workflow.queue_service import WorkflowQueueService
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.analytics import UserId
from shared.py.analytics.catalog.agents import QuestionAnswered, QuestionAsked

QUESTION = WaitCondition.QUESTION_ANSWERED
#: What closed an open question: the user's reply, the event it waited on, or a new run of its owner.
ClosedBy = Literal["reply", "event", "new_run"]


class QuestionNotResumedError(RuntimeError):
    """An answered question's run could not be queued; the answer is not lost silently."""


async def ask_question(
    run: AgentConfigurableView,
    user_id: str,
    question: str,
    *,
    about: str,
    choices: Sequence[str] = (),
    connects_integration: str | None = None,
) -> WaitDocument | None:
    """Keep the run's owner waiting on its question, with what it is about and the answers it offers; None for a run speaking for nobody."""
    waiter = waiter_of(run)
    if waiter is None or not run.conversation_id:
        return None
    kind, waiter_id = waiter
    key = WaitKey(
        user_id=user_id,
        condition=QUESTION,
        subject_id=run.conversation_id,
        waiter=kind,
        waiter_id=waiter_id,
    )
    asked = await wait_repository.keep(
        key,
        WaitUpdate(
            subject_name=question,
            stream_id=run.stream_id,
            about=about,
            choices=list(choices),
            connects_integration=connects_integration,
        ),
    )
    capture(UserId(user_id), QuestionAsked(waiter=kind.value))
    return asked


async def questions_asked_in(user_id: str, conversation_id: str) -> list[WaitDocument]:
    """Return the open questions asked in the conversation, oldest first, without closing them."""
    asked = await wait_repository.find_met(user_id, QUESTION, conversation_id)
    return sorted(asked, key=lambda wait: wait.created_at)


async def open_question_of(user_id: str, waiter: WaiterKind, waiter_id: str) -> WaitDocument | None:
    """Return the question the waiter's last run left open, without closing it."""
    asked = await wait_repository.find_waiting(user_id, QUESTION, waiter, waiter_id)
    return asked[0] if asked else None


async def questions_sent_to(user_id: str, reply_to: str) -> list[WaitDocument]:
    """Return the open questions sent to this bot chat, oldest first."""
    return await wait_repository.find_open(user_id, QUESTION, reply_to=reply_to)


async def open_todo_questions(user_id: str) -> dict[str, str]:
    """Return the question each of the user's tracked todos is waiting on, by todo id."""
    asked = await wait_repository.find_open(user_id, QUESTION, waiter=WaiterKind.TODO)
    return {wait.waiter_id: wait.subject_name for wait in asked}


async def take_question_of(
    user_id: str, waiter: WaiterKind, waiter_id: str, via: ClosedBy
) -> WaitDocument | None:
    """Close the question the waiter's last run left open and return it; None when none is open."""
    asked = await wait_repository.find_waiting(user_id, QUESTION, waiter, waiter_id)
    closed = [wait for wait in asked if await close_question(wait, via)]
    return closed[0] if closed else None


@unit_of_work
async def close_question(question: WaitDocument, via: ClosedBy) -> bool:
    """Close this question once; False when its answer, or its expiry, came first."""
    uow = current_unit()
    closed = await wait_repository.take(question)
    if closed is None:
        return False
    waited = datetime.now(UTC) - closed.created_at
    answered = QuestionAnswered(
        via=via, waiter=closed.waiter.value, waited_minutes=int(waited.total_seconds()) // 60
    )

    async def _capture() -> None:
        capture(UserId(question.user_id), answered)

    uow.after_commit(_capture)
    return True


async def resume_with_answer(
    question: WaitDocument, answer: str, via: ClosedBy, *, typed: str | None = None
) -> bool:
    """Close the question and continue its owner's run with the answer; False when it was already closed.

    A todo runs again on the thread that asked, a workflow fires with the answer in its context, a
    chat's executor hears it in the chat that asked. typed is the user's own message, which may let
    the run act unasked; answer may be the offered choice it was matched to, in GAIA's words.
    """
    if not await close_question(question, via):
        return False
    match question.waiter:
        case WaiterKind.TODO:
            origin = TriggerOrigin(
                subscription_id=question.id,
                trigger_name=QUESTION_ANSWERED_TRIGGER,
                payload=QuestionAnsweredPayload(
                    conversation_id=question.subject_id,
                    question=question.subject_name,
                    answer=answer,
                    typed=typed,
                ).model_dump(),
            )
            pool = await RedisPoolManager.get_pool()
            await enqueue_worker_job(pool, EXECUTE_TRACKED_TODO_TASK, question.waiter_id, origin)
        case WaiterKind.WORKFLOW:
            brief = question_answered_brief(question.subject_name, answer)
            if not await WorkflowQueueService.queue_workflow_execution(
                question.waiter_id,
                question.user_id,
                context={WAIT_MET_CONTEXT_KEY: brief},
                answered=(
                    TypedAnswer(question=question.subject_name, words=typed) if typed else None
                ),
            ):
                raise QuestionNotResumedError(question.waiter_id)
        case WaiterKind.CHAT:
            from app.agents.core.background.executor_runner import (  # noqa: PLC0415 -- the executor runner reaches this module through the tracked-todo service, so a top-level import is circular
                deliver_to_executor,
            )

            await deliver_to_executor(
                question.waiter_id,
                AuthenticatedUser(user_id=question.user_id),
                question_answered_brief(question.subject_name, answer),
            )
    return True
