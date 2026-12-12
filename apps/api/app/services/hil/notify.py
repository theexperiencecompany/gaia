"""Wake a user who is not watching when an approval or a question is waiting.

The approval's entry in the conversation log is its record: open clients render
it off the events stream and a bot's conversation follower asks about it. The
phone is woken by a push. An approval asked in GAIA's own work (a todo's or a
workflow's chat) has no follower, so it also goes to the chat app that work's
results go to, as its question and a link to that chat.

A question or a browser step from GAIA's own work is not sent when it is made: it
is queued, and the ask batch (ask_batch_tasks.py) sends everything queued for the user
inside ASK_BATCH_WINDOW as one message, or holds it for the brief when its todo reports
there. In a chat someone follows, the reply that asks it is already in front of them.
"""

from pydantic import BaseModel

from app.constants.notifications import (
    APPROVAL_CHAT_LINK_LABEL,
    APPROVAL_PUSH_TITLE,
    ASK_BATCH_SCHEDULED_KEY_PREFIX,
    ASK_BATCH_SCHEDULED_MARGIN,
    ASK_BATCH_TASK,
    ASK_BATCH_WINDOW,
    ASK_HANDOFFS_KEY_PREFIX,
    ASK_HANDOFFS_TTL_SECONDS,
    NotificationKind,
)
from app.db.redis import redis_cache
from app.db.repositories.waits import wait_repository
from app.models.notification.details_models import ApprovalNotification
from app.models.notification.notification_models import (
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
    notification_id,
)
from app.models.wait_models import WaitDocument
from app.services.delivery.unwatched import is_unwatched, unwatched_chat, waiting_channels
from app.services.hil.utils import GatedApproval
from app.services.notification_service import notification_service
from app.utils.artifact_utils import FILE_LINKS
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job


class PendingHandoffAsk(BaseModel):
    """A browser step waiting on the user, as the ask batch tells it: the step, and where to take it."""

    conversation_id: str
    text: str
    #: A ready link line: its label and where it opens.
    link: str


async def notify_approval_pending(approval: GatedApproval) -> None:
    """Push the pending approval to the user's phones, and to their chat app when no bot follows its chat."""
    chat = await unwatched_chat(approval.user_id, approval.conversation_id)
    await notification_service.notify(
        NotificationRequest(
            id=notification_id(approval.user_id, "approval", approval.approval_id),
            user_id=approval.user_id,
            source=NotificationSourceEnum.APPROVAL,
            channels=waiting_channels(chat),
            content=NotificationContent(title=APPROVAL_PUSH_TITLE, body=approval.summary),
            details=ApprovalNotification(
                kind=NotificationKind.APPROVAL,
                conversation_id=approval.conversation_id,
                approval_id=approval.approval_id,
            ),
            message=_asked_in(
                approval.conversation_id, approval.question, APPROVAL_CHAT_LINK_LABEL
            ),
        )
    )


async def notify_question_pending(asked: WaitDocument) -> None:
    """Queue a question GAIA's own work asked for the user's next ask batch; none for a chat someone follows."""
    if await is_unwatched(asked.user_id, asked.subject_id):
        await queue_for_ask_batch(asked)


async def queue_for_ask_batch(wait: WaitDocument) -> None:
    """Queue an ask for the user's next ask batch; once per wait, however often it is asked."""
    if await wait_repository.queue_announcement(wait):
        await schedule_ask_batch(wait.user_id)


async def queue_handoff_ask(user_id: str, handoff_id: str, ask: PendingHandoffAsk) -> None:
    """Queue a browser step a background run waits on for the user's next ask batch."""
    key = f"{ASK_HANDOFFS_KEY_PREFIX}{user_id}"
    await redis_cache.client.hset(key, mapping={handoff_id: ask.model_dump_json()})
    await redis_cache.client.expire(key, ASK_HANDOFFS_TTL_SECONDS)
    await schedule_ask_batch(user_id)


async def pending_handoff_asks(user_id: str) -> dict[str, PendingHandoffAsk]:
    """Return the user's queued browser asks by handoff id."""
    raw = await redis_cache.client.hgetall(f"{ASK_HANDOFFS_KEY_PREFIX}{user_id}")
    return {
        handoff_id: PendingHandoffAsk.model_validate_json(value)
        for handoff_id, value in raw.items()
    }


async def clear_handoff_asks(user_id: str, handoff_ids: list[str]) -> None:
    """Drop browser asks the batch has told or folded into the question about them."""
    if handoff_ids:
        await redis_cache.client.hdel(f"{ASK_HANDOFFS_KEY_PREFIX}{user_id}", *handoff_ids)


async def schedule_ask_batch(user_id: str) -> None:
    """Send the user's queued asks once ASK_BATCH_WINDOW has passed; asks queued meanwhile join that one job.

    The mark says a job is waiting and has not started. The job clears it before it takes
    the queued asks, so an ask queued after that finds no mark and schedules the next job.
    """
    marked = await redis_cache.client.set(
        f"{ASK_BATCH_SCHEDULED_KEY_PREFIX}{user_id}",
        "1",
        nx=True,
        ex=int((ASK_BATCH_WINDOW + ASK_BATCH_SCHEDULED_MARGIN).total_seconds()),
    )
    if not marked:
        return
    try:
        pool = await RedisPoolManager.get_pool()
        await enqueue_worker_job(pool, ASK_BATCH_TASK, user_id, _defer_by=ASK_BATCH_WINDOW)
    except Exception:
        await clear_ask_batch_mark(user_id)
        raise


async def clear_ask_batch_mark(user_id: str) -> None:
    """Say no ask batch job is waiting for the user: it started, or it could not be queued."""
    await redis_cache.client.delete(f"{ASK_BATCH_SCHEDULED_KEY_PREFIX}{user_id}")


def _asked_in(conversation_id: str, question: str, link_label: str) -> str:
    """Word what waits as its question, then a link to its chat."""
    link = f"[{link_label}]({FILE_LINKS.conversation_page(conversation_id)})"
    return f"**{question}**\n\n{link}"
