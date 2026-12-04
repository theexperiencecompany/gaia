"""Waits: remember who to pick back up when GAIA asks the user to do something, and queue them once done.

An ask site calls wait_for_user with the run that asked; the site where the thing gets done
calls report_wait_met. Each wait becomes one resume_waiter job (wait_tasks), which claims it and
picks the waiter back up however its kind resumes: a chat, a tracked todo or a workflow.

A question (ask_user) is a wait too: open in the conversation it was asked in until the
answer, or an event its waiter waits on, takes it, or its three days pass.
"""

from datetime import UTC, datetime
from typing import Literal

from app.constants.log_tags import LogTag
from app.constants.waits import RESUME_WAITER_TASK, WaitCondition, WaiterKind
from app.db.repositories.waits import wait_repository
from app.models.agent_config import AgentConfigurableView
from app.models.wait_models import WaitDocument, WaitKey, WaitUpdate
from app.services.analytics_service import capture
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.analytics import UserId
from shared.py.analytics.catalog.agents import QuestionAnswered, QuestionAsked
from shared.py.wide_events import log

#: What closed an open question: the user's reply, the event it waited on, or a new run of its owner.
ClosedBy = Literal["reply", "event", "new_run"]


def _waiter(run: AgentConfigurableView) -> tuple[WaiterKind, str] | None:
    """Who the run speaks for: the user's chat, or the todo or workflow a background run executes."""
    if run.execution_mode == "background":
        if run.active_todo_id:
            return WaiterKind.TODO, run.active_todo_id
        if run.workflow_id:
            return WaiterKind.WORKFLOW, run.workflow_id
        return None
    if run.conversation_id:
        return WaiterKind.CHAT, run.conversation_id
    return None


async def wait_for_user(
    run: AgentConfigurableView,
    user_id: str,
    condition: WaitCondition,
    subject_id: str,
    subject_name: str,
) -> None:
    """Keep the run's waiter until the user meets condition on subject_id; a run speaking for nobody keeps nothing."""
    waiter = _waiter(run)
    if waiter is None:
        return
    kind, waiter_id = waiter
    await wait_repository.keep(
        WaitKey(
            user_id=user_id,
            condition=condition,
            subject_id=subject_id,
            waiter=kind,
            waiter_id=waiter_id,
        ),
        WaitUpdate(subject_name=subject_name, stream_id=run.stream_id),
    )


async def report_wait_met(user_id: str, condition: WaitCondition, subject_id: str) -> None:
    """Queue a resume for every waiter on the subject; never fails the caller, whose change already committed.

    The waits stay on file until their job claims them, so one that could not be queued is
    picked up by the next report instead of being lost.
    """
    try:
        waits = await wait_repository.find_met(user_id, condition, subject_id)
        if not waits:
            return
        pool = await RedisPoolManager.get_pool()
        for wait in waits:
            await enqueue_worker_job(pool, RESUME_WAITER_TASK, user_id, wait.id)
    except Exception as e:
        log.error(
            f"{LogTag.AGENT} Failed to queue the waiters on a met condition",
            condition=condition.value,
            subject_id=subject_id,
            error=str(e),
            error_type=type(e).__name__,
        )


async def ask_question(run: AgentConfigurableView, user_id: str, question: str) -> str | None:
    """Keep the run's waiter on its question and return the conversation it is asked in; None for a run speaking for nobody."""
    waiter = _waiter(run)
    if waiter is None or not run.conversation_id:
        return None
    kind, waiter_id = waiter
    await wait_repository.keep(
        WaitKey(
            user_id=user_id,
            condition=WaitCondition.QUESTION_ANSWERED,
            subject_id=run.conversation_id,
            waiter=kind,
            waiter_id=waiter_id,
        ),
        WaitUpdate(subject_name=question, stream_id=run.stream_id),
    )
    capture(UserId(user_id), QuestionAsked(waiter=kind.value))
    return run.conversation_id


async def take_question(user_id: str, conversation_id: str) -> WaitDocument | None:
    """Close the question open in the conversation as the user's reply answers it; the newest when more than one waits."""
    asked = await wait_repository.find_met(
        user_id, WaitCondition.QUESTION_ANSWERED, conversation_id
    )
    return await _close_newest(user_id, asked, "reply")


async def open_question_of(user_id: str, waiter: WaiterKind, waiter_id: str) -> WaitDocument | None:
    """Return the question the waiter's last run left open, without closing it."""
    asked = await wait_repository.find_waiting(
        user_id, WaitCondition.QUESTION_ANSWERED, waiter, waiter_id
    )
    return asked[0] if asked else None


async def take_question_of(
    user_id: str, waiter: WaiterKind, waiter_id: str, via: ClosedBy
) -> WaitDocument | None:
    """Close the question the waiter's last run left open and return it; None when none is open."""
    asked = await wait_repository.find_waiting(
        user_id, WaitCondition.QUESTION_ANSWERED, waiter, waiter_id
    )
    return await _close_newest(user_id, asked, via)


async def close_question(question: WaitDocument, via: ClosedBy) -> bool:
    """Close this question; False when its answer, or its expiry, came first."""
    return await _close_newest(question.user_id, [question], via) is not None


async def _close_newest(
    user_id: str, asked: list[WaitDocument], via: ClosedBy
) -> WaitDocument | None:
    taken = [await wait_repository.take(wait.id, user_id=user_id) for wait in asked]
    closed = max(
        (wait for wait in taken if wait is not None),
        key=lambda wait: wait.created_at,
        default=None,
    )
    if closed is not None:
        waited = datetime.now(UTC) - closed.created_at
        capture(
            UserId(user_id),
            QuestionAnswered(
                via=via,
                waiter=closed.waiter.value,
                waited_minutes=int(waited.total_seconds()) // 60,
            ),
        )
    return closed
