"""The phone: a push for every kind of news, and the chat it opens.

News a listed chat already holds opens that chat. Anything else is first logged as a Notice in
the phone's standing chat, as a bot's DM keeps it on Telegram, so it can be read again and
answered. The phone never holds a message for quiet hours: it arrives at once without a sound.
"""

from dataclasses import dataclass
from typing import override

from app.constants.hil import HIL_APPROVAL_TIMEOUT_SECONDS
from app.constants.notifications import (
    FROM_GAIA_CONVERSATION_TITLE,
    FROM_GAIA_LOCK_PREFIX,
    FROM_GAIA_LOCK_TIMING,
    PUSH_BODY_MAX_CHARS,
    PUSH_SEND_JOB_PREFIX,
    PUSH_SEND_TASK,
    PUSH_SOUND_GAP_SECONDS,
    PUSH_SOUND_KEY,
    PUSH_TTL,
    PUSH_TTL_EXPIRING,
    PUSH_TTL_USER_TIMED,
    QUIET_HOURS_EXEMPT,
    DeliveryChannelType,
    NotificationChannel,
    NotificationKind,
    ProactiveMessageClass,
)
from app.constants.push_policy import (
    PUSH_POLICY,
    Loudness,
    PushChannel,
    PushPolicy,
    PushScreen,
)
from app.db.redis import redis_cache
from app.db.repositories.conversations import conversation_repository
from app.models.chat_models import SystemPurpose
from app.models.conversation_log_models import Notice
from app.models.notification.details_models import (
    ApprovalNotification,
    BrowserStepNotification,
    NotificationDetails,
    QuestionNotification,
    ReminderNotification,
    WorkflowCompletedNotification,
)
from app.models.notification.notification_models import ChannelDeliveryStatus, NotificationRequest
from app.models.push_models import PushData, PushMessage
from app.services.conversation.runtime import runtime_ports
from app.services.conversation_service import SystemChat, log_in_system_conversation
from app.services.delivery.chat_channel import phones_in_reach
from app.services.notification.channels.base import ChannelAdapter
from app.services.notification.channels.external import (
    notice_origin,
    notification_links,
    render_notification_text,
)
from app.services.quiet_hours import quiet_hours_end
from app.utils.message_breaks import split_message_bubbles
from app.utils.plain_text import cut_at_word, plain_text
from app.utils.redis_lock import DistributedLock
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job

#: What may break through a Focus: everything quiet hours never hold but a reply to the user's own act.
_INTERRUPTING = QUIET_HOURS_EXEMPT - {ProactiveMessageClass.USER_TRIGGERED}
_EDITIONS = frozenset({NotificationKind.BRIEFING_DAILY, NotificationKind.BRIEFING_WEEKLY})
_ASKING = frozenset({NotificationKind.APPROVAL, NotificationKind.QUESTION, NotificationKind.ASKS})


@dataclass(frozen=True, slots=True)
class PhoneNews:
    """A push, and the Notice its chat needs first; None when a chat already says it."""

    message: PushMessage
    notice: Notice | None


class PushChannelAdapter(ChannelAdapter[PhoneNews]):
    """Queues the notification for every phone of the user that has notifications on."""

    @property
    @override
    def channel_type(self) -> DeliveryChannelType:
        return NotificationChannel.MOBILE

    @override
    def can_handle(self, notification: NotificationRequest) -> bool:
        """Return whether the notification says what it is about, which decides how it behaves on a phone."""
        return notification.details is not None

    @override
    async def transform(self, notification: NotificationRequest) -> PhoneNews:
        """Word the push and say how loud it is, by its kind's policy and the user's quiet hours."""
        details = notification.details
        if details is None:
            raise TypeError(f"push notification {notification.id} names no kind")
        policy = PUSH_POLICY[details.kind]
        title, body = _words(notification, details.kind)
        loudness = await _loudness(notification, policy)
        links = notification_links(notification)
        text = render_notification_text(notification)
        message = PushMessage(
            title=title,
            body=body,
            loudness=loudness,
            sound=loudness is not Loudness.QUIET,
            category=policy.category,
            channel=_android_channel(loudness, details.kind),
            ttl_seconds=_ttl_seconds(notification, details.kind),
            data=PushData(
                notification_id=notification.id,
                user_id=notification.user_id,
                kind=details.kind,
                opens=policy.opens,
                conversation_id=_chat_of(details) or notification.conversation_id,
                approval_id=details.approval_id
                if isinstance(details, ApprovalNotification)
                else None,
                reminder_id=details.reminder_id
                if isinstance(details, ReminderNotification)
                else None,
                link=links[0].url if links and policy.opens is PushScreen.BROWSER else None,
            ),
        )
        if policy.in_own_chat:
            return PhoneNews(message, None)
        notice = Notice(
            id=f"notice:{notification.id}",
            text=text,
            origin=notice_origin(notification),
            links=links,
        )
        return PhoneNews(message, notice)

    @override
    async def deliver(self, content: PhoneNews, user_id: str) -> ChannelDeliveryStatus:
        """Log the Notice, then hand the push to the job that sends it and retries; a skip with no phone."""
        if not await phones_in_reach(user_id):
            return self._skipped("push: no registered device")
        message = content.message
        if content.notice is not None:
            chat = await _keep_in_standing_chat(user_id, content.notice)
            message = message.model_copy(
                update={"data": message.data.model_copy(update={"conversation_id": chat})}
            )
        if message.loudness is Loudness.BUZZ and not await _may_sound(user_id):
            message = message.model_copy(update={"sound": False})
        await enqueue_worker_job(
            await RedisPoolManager.get_pool(),
            PUSH_SEND_TASK,
            message,
            _job_id=f"{PUSH_SEND_JOB_PREFIX}{message.data.notification_id}",
        )
        return self._success()


def _words(notification: NotificationRequest, kind: NotificationKind) -> tuple[str | None, str]:
    """Return the push's title and body in plain words, never the same words twice.

    An edition is headed by its headline, not its name. A message that is only its title
    has no title: iOS heads it with the app's name.
    """
    title = notification.content.title
    text = render_notification_text(notification)
    if kind in _EDITIONS:
        title, _, text = text.partition("\n\n")
    heading = plain_text(title)
    spoken = plain_text("\n\n".join(split_message_bubbles(text)))
    body = spoken.removeprefix(heading).strip()
    if not body:
        return None, heading
    return heading, cut_at_word(body, PUSH_BODY_MAX_CHARS)


async def _loudness(notification: NotificationRequest, policy: PushPolicy) -> Loudness:
    message_class = notification.message_class
    if message_class in _INTERRUPTING:
        return Loudness.INTERRUPT
    if message_class not in QUIET_HOURS_EXEMPT and await quiet_hours_end(notification.user_id):
        return Loudness.QUIET
    return policy.loudness


def _android_channel(loudness: Loudness, kind: NotificationKind) -> PushChannel:
    match loudness:
        case Loudness.INTERRUPT:
            return PushChannel.URGENT
        case Loudness.QUIET:
            return PushChannel.QUIET
        case Loudness.BUZZ:
            return PushChannel.ASKS if kind in _ASKING else PushChannel.MESSAGES


def _ttl_seconds(notification: NotificationRequest, kind: NotificationKind) -> int:
    if kind is NotificationKind.APPROVAL:
        return HIL_APPROVAL_TIMEOUT_SECONDS
    by_class = {
        ProactiveMessageClass.EXPIRING: PUSH_TTL_EXPIRING,
        ProactiveMessageClass.USER_TIMED: PUSH_TTL_USER_TIMED,
    }
    return int(by_class.get(notification.message_class, PUSH_TTL).total_seconds())


def _chat_of(details: NotificationDetails) -> str | None:
    """Return the chat the details name as where the news is, when they name one."""
    if isinstance(
        details,
        ApprovalNotification
        | BrowserStepNotification
        | QuestionNotification
        | WorkflowCompletedNotification,
    ):
        return details.conversation_id
    return None


async def _may_sound(user_id: str) -> bool:
    """Whether the user's phones made no sound in the last minute; claims this minute's when so."""
    return bool(
        await redis_cache.client.set(
            PUSH_SOUND_KEY.format(user_id=user_id), "1", nx=True, ex=PUSH_SOUND_GAP_SECONDS
        )
    )


async def _keep_in_standing_chat(user_id: str, notice: Notice) -> str:
    """Log notice in the user's From GAIA chat, opening it once, and return the chat's id."""
    # Locked, so two first messages at once never open two chats.
    lock = DistributedLock(f"{FROM_GAIA_LOCK_PREFIX}{user_id}", **FROM_GAIA_LOCK_TIMING)
    async with lock.hold() as held:
        if not held:
            raise RuntimeError("the lock on the user's From GAIA chat could not be taken")
        existing = await conversation_repository.find_system_conversation(
            user_id, SystemPurpose.FROM_GAIA
        )
        chat = SystemChat(
            user_id,
            FROM_GAIA_CONVERSATION_TITLE,
            SystemPurpose.FROM_GAIA,
            existing.conversation_id if existing else None,
        )
        opened = await log_in_system_conversation(runtime_ports(), chat, notice)
    return opened.conversation_id
