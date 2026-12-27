"""Ring the phone for what is still unread in a chat of GAIA's own apps, and keep the app icon's count."""

from arq import Retry

from app.constants.chat import UNTITLED_CONVERSATION
from app.constants.fixed_messages import REPLY_FAILED, REPLY_WITHOUT_WORDS
from app.constants.notifications import (
    PUSH_BODY_MAX_CHARS,
    PUSH_FAILED_REASON,
    PUSH_SEND_MAX_TRIES,
    PUSH_SEND_RETRY_DELAY,
    PUSH_TTL,
    ProactiveMessageClass,
)
from app.constants.push_policy import PUSH_POLICY, ChatNews, Loudness
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.conversations import conversation_repository
from app.models.conversation_log_models import Reply
from app.models.push_models import ApprovalRing, PushData, PushMessage, ReplyRing
from app.services.conversation.tell_queue import tell_user
from app.services.delivery.chat_channel import is_phone_reachable
from app.services.notification.expo_push import ExpoUnavailableError, set_badge
from app.services.notification.push_manner import android_channel, loudness_for, queue_push
from app.utils.plain_text import cut_at_word, spoken_text
from app.workers.task_envelope import RETRY_BACKOFF_BASE, ArqJobContext
from shared.py.wide_events import log

RUNG = "rung"
READ = "read"
NO_PHONE = "no_phone"
DECIDED = "decided"


async def ring_for_reply(_ctx: ArqJobContext, ring: ReplyRing) -> str:
    """Push the reply to the user's phones when its chat is still unread; the next one replaces it there."""
    log.set(user={"id": ring.user_id}, conversation={"id": ring.conversation_id})
    if not await is_phone_reachable(ring.user_id):
        return NO_PHONE
    title = await conversation_repository.unread_chat_title(
        ring.conversation_id, user_id=ring.user_id
    )
    if title is None:
        return READ
    kind = ChatNews.REPLY_FAILED if ring.failed else ChatNews.REPLY
    policy = PUSH_POLICY[kind]
    message_class = (
        ProactiveMessageClass.USER_TRIGGERED
        if ring.answers_phone
        else ProactiveMessageClass.ROUTINE
    )
    loudness = await loudness_for(ring.user_id, message_class, policy)
    await queue_push(
        PushMessage(
            title=None if title == UNTITLED_CONVERSATION else title,
            body=REPLY_FAILED if ring.failed else await _words_of(ring),
            loudness=loudness,
            sound=loudness is not Loudness.QUIET,
            category=policy.category,
            channel=android_channel(loudness, policy),
            ttl_seconds=int(PUSH_TTL.total_seconds()),
            replaces=ring.conversation_id,
            data=PushData(
                notification_id=ring.reply_id,
                user_id=ring.user_id,
                kind=kind,
                opens=policy.opens,
                conversation_id=ring.conversation_id,
            ),
        )
    )
    return RUNG


async def _words_of(ring: ReplyRing) -> str:
    """Return the reply's first words; a reply of cards alone has none, so a line says to open the chat.

    A temporary chat's words never leave it for a lock screen, so it gets that line too.
    """
    if await conversation_repository.temporary_kind(ring.conversation_id, user_id=ring.user_id):
        return REPLY_WITHOUT_WORDS
    entries = await conversation_log_repository.read_log(
        ring.conversation_id, user_id=ring.user_id, reply_ids=[ring.reply_id]
    )
    for logged in entries or ():
        if isinstance(logged.entry, Reply) and (words := spoken_text(logged.entry.text)):
            return cut_at_word(words, PUSH_BODY_MAX_CHARS)
    return REPLY_WITHOUT_WORDS


async def ring_for_approval(_ctx: ArqJobContext, ring: ApprovalRing) -> str:
    """Tell the user's phone about an approval nobody has seen or decided yet."""
    user_id = ring.tell.user_id
    log.set(user={"id": user_id}, approval_id=ring.approval_id)
    if not await is_phone_reachable(user_id):
        return NO_PHONE
    approval = await approval_ledger_repository.get_by_approval_id(ring.approval_id)
    if approval is None or approval.outcome is not None:
        return DECIDED
    if (
        await conversation_repository.unread_chat_title(ring.conversation_id, user_id=user_id)
        is None
    ):
        return READ
    await tell_user(ring.tell)
    return RUNG


async def send_badge(ctx: ArqJobContext, user_id: str) -> str:
    """Show the user's unread chats on their iPhones' app icon, after one was read elsewhere."""
    log.set(user={"id": user_id})
    try:
        phones = await set_badge(user_id)
    except ExpoUnavailableError as error:
        job_try = ctx["job_try"]
        if job_try < PUSH_SEND_MAX_TRIES:
            raise Retry(
                defer=PUSH_SEND_RETRY_DELAY * RETRY_BACKOFF_BASE ** (job_try - 1)
            ) from error
        log.fail(PUSH_FAILED_REASON)
        return PUSH_FAILED_REASON
    return f"accepted:{phones}"
