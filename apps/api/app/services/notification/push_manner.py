"""How a push arrives: how loud, on which Android channel, and one sound a minute."""

from app.constants.notifications import (
    PUSH_SEND_JOB_PREFIX,
    PUSH_SEND_TASK,
    PUSH_SOUND_GAP_SECONDS,
    PUSH_SOUND_KEY,
    QUIET_HOURS_EXEMPT,
    NotificationKind,
    ProactiveMessageClass,
)
from app.constants.push_policy import Loudness, PushChannel, PushKind, PushPolicy
from app.db.redis import redis_cache
from app.models.push_models import PushMessage
from app.services.quiet_hours import quiet_hours_end
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job

#: What may break through a Focus: everything quiet hours never hold but a reply to the user's own act.
_INTERRUPTING = QUIET_HOURS_EXEMPT - {ProactiveMessageClass.USER_TRIGGERED}
_ASKING: frozenset[PushKind] = frozenset(
    {NotificationKind.APPROVAL, NotificationKind.QUESTION, NotificationKind.ASKS}
)


async def loudness_for(
    user_id: str, message_class: ProactiveMessageClass, policy: PushPolicy
) -> Loudness:
    """Return how loud a push is, by how urgent it is, the user's quiet hours and its kind."""
    if message_class in _INTERRUPTING:
        return Loudness.INTERRUPT
    if message_class not in QUIET_HOURS_EXEMPT and await quiet_hours_end(user_id):
        return Loudness.QUIET
    return policy.loudness


def android_channel(loudness: Loudness, kind: PushKind) -> PushChannel:
    """Return the Android channel that is as loud as the push."""
    match loudness:
        case Loudness.INTERRUPT:
            return PushChannel.URGENT
        case Loudness.QUIET:
            return PushChannel.QUIET
        case Loudness.BUZZ:
            return PushChannel.ASKS if kind in _ASKING else PushChannel.MESSAGES


async def queue_push(message: PushMessage) -> None:
    """Hand the push to the job that sends it, without a sound when one was made within the minute."""
    if message.loudness is Loudness.BUZZ and not await _may_sound(message.data.user_id):
        message = message.model_copy(update={"sound": False})
    await enqueue_worker_job(
        await RedisPoolManager.get_pool(),
        PUSH_SEND_TASK,
        message,
        _job_id=f"{PUSH_SEND_JOB_PREFIX}{message.data.notification_id}",
    )


async def _may_sound(user_id: str) -> bool:
    """Whether the user's phones made no sound in the last minute; claims this minute's when so."""
    return bool(
        await redis_cache.client.set(
            PUSH_SOUND_KEY.format(user_id=user_id), "1", nx=True, ex=PUSH_SOUND_GAP_SECONDS
        )
    )
