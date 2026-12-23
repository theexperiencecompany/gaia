"""Pick a waiter back up once the user did what GAIA asked, from the job report_wait_met queued.

Each WaiterKind resumes its own way: a chat logs the news on its conversation and answers,
a task gets a run. Both are told the same thing: what was
done, how long ago it was asked, and to stay read-only until the user confirms anything else.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from types import MappingProxyType

from arq import Retry

from app.agents.prompts.wait_prompts import WAIT_MET_SENTENCES, wait_met_entry
from app.agents.tools.run_record import unblock_integration
from app.constants.log_tags import LogTag
from app.constants.waits import (
    RESUME_WAITER_MAX_TRIES,
    RESUME_WAITER_RETRY_DELAY,
    WaitCondition,
    WaiterKind,
)
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.waits import wait_repository
from app.models.conversation_log_models import WaitMet
from app.models.task_models import TaskAnswer
from app.models.user_models import AuthenticatedUser
from app.models.wait_models import WaitDocument
from app.services.analytics_service import capture
from app.services.conversation.log import accept
from app.services.conversation.runtime import runtime_ports
from app.services.question_service import open_question_of, resume_with_answer
from app.utils.auth_utils import require_owner
from app.utils.timezone import age_since
from app.workers.task_envelope import ArqJobContext
from shared.py.analytics import UserId
from shared.py.analytics.catalog.agents import WaitResumed
from shared.py.wide_events import log


async def _resume_chat(wait: WaitDocument, user: AuthenticatedUser, _entry: str) -> None:
    # Logged on the chat, it wakes the step like a message: the user hears back at once.
    met = WaitMet(
        id=f"wait_met:{wait.id}:{wait.created_at.isoformat()}",
        condition=wait.condition,
        subject_name=wait.subject_name,
        asked_at=wait.created_at,
    )
    await accept(runtime_ports(), wait.waiter_id, user.user_id, met)


async def _resume_task(wait: WaitDocument, _user: AuthenticatedUser, entry: str) -> None:
    await task_event_repository.answer(
        wait.user_id,
        wait.waiter_id,
        f"{wait.condition.value}:{wait.id}:{wait.created_at.isoformat()}",
        TaskAnswer(note=entry),
        datetime.now(UTC),
    )


_RESUMERS: MappingProxyType[
    WaiterKind, Callable[[WaitDocument, AuthenticatedUser, str], Awaitable[None]]
] = MappingProxyType(
    {
        WaiterKind.CHAT: _resume_chat,
        WaiterKind.TASK: _resume_task,
    }
)


async def _resume(wait: WaitDocument) -> None:
    user = await require_owner(wait.user_id)
    # The asking run blocked the integration after its card; if it is still live it must be able to use it now.
    if wait.condition is WaitCondition.INTEGRATION_CONNECTED and wait.stream_id:
        await unblock_integration(wait.stream_id, wait.subject_id)
    # A task whose last run asked about this continues that run, the event its answer:
    # what the user did, under the run's own rules, not the read-only ones a fresh wake gets.
    if wait.waiter is not WaiterKind.CHAT and (
        question := await open_question_of(wait.user_id, wait.waiter, wait.waiter_id)
    ):
        met = WAIT_MET_SENTENCES[wait.condition].format(name=wait.subject_name)
        if await resume_with_answer(question, met, "event"):
            return
    entry = wait_met_entry(wait.condition, wait.subject_name, age_since(wait.created_at))
    await _RESUMERS[wait.waiter](wait, user, entry)


async def resume_waiter(ctx: ArqJobContext, user_id: str, wait_id: str) -> str:
    """Claim the wait, tell its waiter what the user did and how long ago it was asked, and let it pick back up.

    The wait is dropped only once the resume went through. A failed try keeps the lease and
    retries; the last one releases it for the next report of the condition.
    """
    job_id = ctx["job_id"]
    wait = await wait_repository.claim(wait_id, user_id=user_id, job_id=job_id)
    if wait is None:
        return f"resume_waiter {wait_id}: already picked up or expired"
    try:
        await _resume(wait)
    except Exception as e:
        job_try = ctx.get("job_try", 1)
        if job_try >= RESUME_WAITER_MAX_TRIES:
            await wait_repository.release(wait_id, job_id=job_id)
            raise
        defer = RESUME_WAITER_RETRY_DELAY * 2 ** (job_try - 1)
        log.warning(
            f"{LogTag.AGENT} Resuming a waiter failed; the job keeps its wait and retries",
            waiter=wait.waiter.value,
            waiter_id=wait.waiter_id,
            error_type=type(e).__name__,
            error=str(e),
            defer_seconds=defer.total_seconds(),
        )
        raise Retry(defer=defer) from e
    await wait_repository.settle(wait_id, job_id=job_id)
    waited_minutes = int((datetime.now(UTC) - wait.created_at).total_seconds()) // 60
    capture(
        UserId(wait.user_id),
        WaitResumed(
            condition=wait.condition.value,
            waiter=wait.waiter.value,
            waited_minutes=waited_minutes,
        ),
    )
    log.info(
        f"{LogTag.AGENT} Picked a waiter back up",
        condition=wait.condition.value,
        waiter=wait.waiter.value,
        waiter_id=wait.waiter_id,
        waited_minutes=waited_minutes,
    )
    return f"resume_waiter {wait.waiter.value}:{wait.waiter_id}"
