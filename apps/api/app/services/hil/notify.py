"""Wake a user who is not watching when an approval or a question is waiting.

The approval's entry in the conversation log is its record: open clients render
it off the events stream and a bot's conversation follower asks about it. One asked
in a chat of GAIA's own apps wakes the phone. One asked in GAIA's own work (a run in
its task's chat) has no follower, so it goes to the one place that work's results
go to: the phone, or a chat app where a reply answers it (open_items.py). GAIA writes each message
from the facts (tell.py); one tell keyed by what waits, so a replayed gate tells once.

A question or a browser step from GAIA's own work is queued and the ask batch
(ask_batch_tasks.py) tells it right away; what one step raises together (a question and the
connection it waits on) is queued before the batch, so it goes out as one message. A question
whose task reports in the brief is held for the brief.
In a chat someone follows, the reply that asks it is already in front of them.
"""

from pydantic import BaseModel
from redis.exceptions import ResponseError

from app.constants.chat import SourceCategory
from app.constants.notifications import (
    ASK_BATCH_SCHEDULED_KEY_PREFIX,
    ASK_BATCH_SCHEDULED_MARGIN,
    ASK_BATCH_TASK,
    ASK_HANDOFFS_KEY_PREFIX,
    ASK_HANDOFFS_TTL_SECONDS,
    NotificationKind,
    ProactiveMessageClass,
)
from app.db.redis import redis_cache
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.waits import wait_repository
from app.db.unit_of_work import unit_of_work
from app.models.hil_models import ApprovalDescription, ApprovalDetail
from app.models.notification.details_models import ApprovalNotification
from app.models.notification.notification_models import (
    ChannelConfig,
    NotificationSourceEnum,
    notification_id,
)
from app.models.tell_models import ApprovalAsk, AskedWhere, BrowserAsk, Tell, TellLink
from app.models.wait_models import WaitDocument
from app.services.conversation.phone_ring import ring_for_approval
from app.services.conversation.tell_queue import tell_user
from app.services.delivery.chat_channel import (
    ChatChannel,
    Phone,
    bot_chat_address,
    resolve_proactive_target,
)
from app.services.delivery.unwatched import chat_category, is_unwatched, unwatched_place
from app.services.hil.utils import GatedApproval
from app.services.tasks.ask_link import ask_link
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job

_FILES = "Files"


class PendingHandoffAsk(BaseModel):
    """A browser step waiting on the user, queued for the ask batch: what it asks and the page that takes it."""

    conversation_id: str
    ask: BrowserAsk
    link: TellLink | None = None


async def notify_approval_pending(approval: GatedApproval) -> None:
    """Tell the user about the pending approval on their phone or chat app; nothing when a bot already asks it."""
    place = await unwatched_place(approval.user_id, approval.conversation_id)
    category = await chat_category(approval.user_id, approval.conversation_id)
    if place is None and category is SourceCategory.BOT:
        return
    chat = place if isinstance(place, ChatChannel) else None
    if chat is not None:
        # A reply in that chat decides it: it is one of that chat's open items (open_items.py).
        await approval_ledger_repository.address(
            approval.approval_id, bot_chat_address(chat.source, approval.user_id)
        )
    description = approval.description
    task_id = (
        await conversation_repository.get_task_id(
            approval.conversation_id, user_id=approval.user_id
        )
        if chat is not None
        else None
    )
    tell = Tell(
        id=notification_id(approval.user_id, "approval", approval.approval_id),
        user_id=approval.user_id,
        conversation_id=approval.conversation_id,
        facts=(
            ApprovalAsk(
                action=description.headline,
                details=(*description.details, *_files_named(description)),
                changes=tuple(description.changes),
                integration=approval.integration_name,
                answered=AskedWhere.IN_GAIA if chat is None else AskedWhere.REPLY_HERE,
            ),
        ),
        links=(ask_link(approval.user_id),) if task_id is not None else (),
        asks_for_task=task_id,
        source=NotificationSourceEnum.APPROVAL,
        channels=(ChannelConfig(channel_type=(place or Phone()).channel),),
        # Asked by what the user is doing now, so their quiet hours do not hush it.
        message_class=(
            ProactiveMessageClass.USER_TRIGGERED if place is None else ProactiveMessageClass.ROUTINE
        ),
        details=ApprovalNotification(
            kind=NotificationKind.APPROVAL,
            conversation_id=approval.conversation_id,
            approval_id=approval.approval_id,
        ),
    )
    if category is SourceCategory.UI:
        # The chat shows the approval already: the phone rings only when nobody has read it there.
        await ring_for_approval(approval.conversation_id, approval.approval_id, tell)
    else:
        await tell_user(tell)


def _files_named(description: ApprovalDescription) -> list[ApprovalDetail]:
    """Return the files a call sends as one more fact, for a message that can only name them."""
    names = ", ".join(file.name for file in description.files)
    return [ApprovalDetail(label=_FILES, value=names)] if names else []


async def notify_question_pending(
    asked: WaitDocument, connection: WaitDocument | None = None, *, task_run_id: str | None = None
) -> None:
    """Queue a question GAIA's own work asked, and the connection it waits on, for the user's next ask batch.

    None for a chat someone follows, and none yet for a run whose question can wait.
    """
    if not await is_unwatched(asked.user_id, asked.subject_id):
        return
    if task_run_id is not None and await task_event_repository.can_wait(task_run_id):
        await leave_for_brief(asked)
        return
    await queue_for_ask_batch(asked, *([connection] if connection else []))


async def leave_for_brief(asked: WaitDocument) -> None:
    """Let a task's question wait for the brief, which lists what a task has open.

    A user no brief comes to is asked once a day (mail_thread/asking.py).
    """
    target = await resolve_proactive_target(asked.user_id)
    if isinstance(target, ChatChannel):
        # Whatever message brings it, a brief included, a reply in that chat answers it.
        await wait_repository.address(
            asked.id, reply_to=bot_chat_address(target.source, asked.user_id)
        )


async def queue_for_ask_batch(*waits: WaitDocument) -> None:
    """Queue the asks one step raised, then schedule their batch once; none for asks already told.

    A still-queued ask schedules again, in case its job was lost.
    """
    queued = await _queue_together(waits)
    if queued:
        await schedule_ask_batch(queued[0].user_id)


@unit_of_work
async def _queue_together(waits: tuple[WaitDocument, ...]) -> list[WaitDocument]:
    """Queue the waits in one commit, so a batch already scheduled sees a question with its connection or neither."""
    return [wait for wait in waits if await wait_repository.queue_announcement(wait)]


async def queue_handoff_ask(user_id: str, handoff_id: str, ask: PendingHandoffAsk) -> None:
    """Queue a browser step a background run waits on for the user's next ask batch."""
    await queue_handoff_ask_entry(user_id, handoff_id, ask)
    await schedule_ask_batch(user_id)


async def queue_handoff_ask_entry(user_id: str, handoff_id: str, ask: PendingHandoffAsk) -> None:
    """Store one browser ask in the user's queue without scheduling a batch."""
    key = f"{ASK_HANDOFFS_KEY_PREFIX}{user_id}"
    await redis_cache.client.hset(key, mapping={handoff_id: ask.model_dump_json()})
    await redis_cache.client.expire(key, ASK_HANDOFFS_TTL_SECONDS)


def _claimed_handoffs_key(user_id: str, batch_id: str) -> str:
    return f"{ASK_HANDOFFS_KEY_PREFIX}{user_id}:claimed:{batch_id}"


async def take_handoff_asks(user_id: str, batch_id: str) -> dict[str, PendingHandoffAsk]:
    """Move the user's queued browser asks under the batch's own lease and return what the batch holds.

    One RENAME, so two batches never hold a step. A retry of the same batch finds its lease
    still held and gets the same steps back, and nothing queued since.
    """
    client = redis_cache.client
    claimed = _claimed_handoffs_key(user_id, batch_id)
    if not await client.exists(claimed):
        try:
            await client.rename(f"{ASK_HANDOFFS_KEY_PREFIX}{user_id}", claimed)
        except ResponseError:
            return {}
        await client.expire(claimed, ASK_HANDOFFS_TTL_SECONDS)
    return _parse_handoff_asks(await client.hgetall(claimed))


async def finish_handoff_asks(user_id: str, batch_id: str) -> None:
    """Release the batch's lease once its browser asks are told and recorded."""
    await redis_cache.client.delete(_claimed_handoffs_key(user_id, batch_id))


async def release_handoff_asks(user_id: str, batch_id: str) -> None:
    """Put the batch's browser asks back in the user's queue, for a later batch to take."""
    client = redis_cache.client
    claimed = _claimed_handoffs_key(user_id, batch_id)
    held = await client.hgetall(claimed)
    if held:
        queue = f"{ASK_HANDOFFS_KEY_PREFIX}{user_id}"
        await client.hset(queue, mapping=held)
        await client.expire(queue, ASK_HANDOFFS_TTL_SECONDS)
    await client.delete(claimed)


def _parse_handoff_asks(raw: dict[str, str]) -> dict[str, PendingHandoffAsk]:
    return {
        handoff_id: PendingHandoffAsk.model_validate_json(value)
        for handoff_id, value in raw.items()
    }


async def schedule_ask_batch(user_id: str) -> None:
    """Tell the user's queued asks now; asks queued before the job starts join that one job.

    The mark says a job is waiting and has not started. The job clears it before it takes
    the queued asks, so an ask queued after that finds no mark and schedules the next job.
    """
    marked = await redis_cache.client.set(
        f"{ASK_BATCH_SCHEDULED_KEY_PREFIX}{user_id}",
        "1",
        nx=True,
        ex=int(ASK_BATCH_SCHEDULED_MARGIN.total_seconds()),
    )
    if not marked:
        return
    try:
        pool = await RedisPoolManager.get_pool()
        await enqueue_worker_job(pool, ASK_BATCH_TASK, user_id)
    except Exception:
        await clear_ask_batch_mark(user_id)
        raise


async def clear_ask_batch_mark(user_id: str) -> None:
    """Say no ask batch job is waiting for the user: it started, or it could not be queued."""
    await redis_cache.client.delete(f"{ASK_BATCH_SCHEDULED_KEY_PREFIX}{user_id}")
