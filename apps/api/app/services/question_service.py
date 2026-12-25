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
from app.constants.waits import WaitCondition, WaiterKind
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.waits import wait_repository
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.agent_config import AgentConfigurableView
from app.models.task_ask_models import KeptAsk
from app.models.task_models import TaskAnswer, TaskDocument
from app.models.typed_answer import TypedAnswer
from app.models.user_models import AuthenticatedUser
from app.models.wait_models import WaitDocument, WaitKey, WaitUpdate
from app.services.analytics_service import capture
from app.services.wait_service import waiter_of
from shared.py.analytics import UserId
from shared.py.analytics.catalog.agents import QuestionAnswered, QuestionAsked

QUESTION = WaitCondition.QUESTION_ANSWERED
#: What closed an open question: the user's reply, the event it waited on, or a new run of its owner.
ClosedBy = Literal["reply", "event", "new_run", "task_over"]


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
    return await _keep(
        WaitKey(
            user_id=user_id,
            condition=QUESTION,
            subject_id=run.conversation_id,
            waiter=kind,
            waiter_id=waiter_id,
        ),
        WaitUpdate(
            subject_name=question,
            stream_id=run.stream_id,
            about=about,
            choices=list(choices),
            connects_integration=connects_integration,
        ),
    )


async def list_in_short(asked: WaitDocument, *, happened: str, question: str) -> None:
    """Have a task's list show an open question as what came up, then what is asked; a chat has no list."""
    if asked.waiter is WaiterKind.TASK:
        await task_ask_repository.keep(
            KeptAsk(
                user_id=asked.user_id,
                task_id=asked.waiter_id,
                happened=happened,
                question=question,
            )
        )


async def ask_for_task(
    task: TaskDocument,
    conversation_id: str,
    question: str,
    *,
    about: str,
    choices: Sequence[str] = (),
) -> WaitDocument:
    """Keep a task waiting on a question its own code asks; no agent's thread goes on with the answer."""
    return await _keep(
        WaitKey(
            user_id=task.user_id,
            condition=QUESTION,
            subject_id=conversation_id,
            waiter=WaiterKind.TASK,
            waiter_id=task.id,
        ),
        WaitUpdate(subject_name=question, stream_id=None, about=about, choices=list(choices)),
    )


async def _keep(key: WaitKey, asked: WaitUpdate) -> WaitDocument:
    kept = await wait_repository.keep(key, asked)
    capture(UserId(key.user_id), QuestionAsked(waiter=key.waiter.value))
    return kept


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

    A task runs again on the thread that asked; a chat's executor hears it in the chat that asked,
    whichever chat the user answered in. typed is the user's own message, which may let the run act
    unasked; answer may be the offered choice it was matched to, in GAIA's words.
    """
    if question.waiter is WaiterKind.TASK:
        return await _answer_task(question, answer, via, typed)
    if not await close_question(question, via):
        return False
    from app.agents.core.background.executor_runner import (  # noqa: PLC0415 -- the executor runner reaches this module through the task tools, so a top-level import is circular
        deliver_to_executor,
    )

    await deliver_to_executor(
        question.waiter_id,
        AuthenticatedUser(user_id=question.user_id),
        question_answered_brief(question.subject_name, answer),
    )
    return True


@unit_of_work
async def _answer_task(
    question: WaitDocument, answer: str, via: ClosedBy, typed: str | None
) -> bool:
    """Close a task's question and keep its answer for the run that goes on, both or neither."""
    if not await close_question(question, via):
        return False
    return await task_event_repository.answer(
        question.user_id,
        question.waiter_id,
        f"question:{question.id}:{question.created_at.isoformat()}",
        TaskAnswer(
            note=question_answered_brief(question.subject_name, answer),
            # A question no agent asked has no thread to go on with.
            conversation_id=question.subject_id if question.stream_id is not None else None,
            answered=(
                TypedAnswer(question=question.subject_name, words=typed)
                if typed is not None
                else None
            ),
        ),
        datetime.now(UTC),
    )
