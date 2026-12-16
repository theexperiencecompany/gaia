"""The one way GAIA tells a user something on its own: code hands over facts, the comms voice writes it.

tell_user queues the write; the job writes the message from the facts and the
conversation they come from, then sends it through the one notify pipeline. The
writer never sees a URL: each link rides on the notification as a button, which every
surface attaches to the message. A write that fails is retried with backoff for a few
minutes. If it never succeeds the user gets nothing and the team is alerted: no
message is ever worded by code.
"""

from app.agents.llm.client import ainvoke_structured, metered_config
from app.agents.prompts.comms_prompts import tell_prompt
from app.constants.notifications import (
    LINK_BUTTON_LABELS,
    TELL_JOB_PREFIX,
    TELL_TASK,
    LinkPurpose,
)
from app.models.message_models import CHAT_TURNS
from app.models.notification.notification_models import (
    ActionConfig,
    ActionStyle,
    ActionType,
    NotificationAction,
    NotificationContent,
    NotificationRequest,
    NotificationStatus,
    RedirectConfig,
)
from app.models.tell_models import Tell, TellLink, WrittenTell
from app.services.conversation.metrics import TellOutcome, count_tell
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.turns_before import turns_before
from app.services.notification_service import notification_service
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.wide_events import log


async def tell_user(tell: Tell) -> None:
    """Queue the write of the message; keyed by the tell, so a replayed producer tells once."""
    await enqueue_worker_job(
        await RedisPoolManager.get_pool(), TELL_TASK, tell, _job_id=f"{TELL_JOB_PREFIX}{tell.id}"
    )


class TellNotDelivered(Exception):
    """Every channel a written tell was routed to refused it."""


async def write_and_send(tell: Tell) -> None:
    """Write the message from the facts and send it with its links as buttons; raise when the write fails.

    Counted by what delivery did: reached the user, held for quiet hours, or refused everywhere.
    """
    written = await _write(tell)
    notified = await notification_service.notify(
        NotificationRequest(
            id=tell.id,
            user_id=tell.user_id,
            source=tell.source,
            channels=list(tell.channels),
            content=NotificationContent(
                title=written.title,
                body=written.message,
                actions=[_button(link) for link in tell.links] or None,
            ),
            details=tell.details,
            message=written.message,
            message_class=tell.message_class,
        )
    )
    channels = notified.record.channels
    if any(channel.reached_user for channel in channels):
        count_tell(TellOutcome.SENT)
    elif any(channel.status is NotificationStatus.PENDING for channel in channels):
        count_tell(TellOutcome.HELD)
    else:
        # A retry cannot help: each channel already claimed this notification id.
        report_tell_failed(tell, TellNotDelivered(", ".join(c.channel_type for c in channels)))


def report_tell_failed(tell: Tell, cause: BaseException) -> None:
    """Report, loudly, a message that could not be written: the user gets nothing and the team is alerted."""
    count_tell(TellOutcome.FAILED)
    log.error(
        "tell: the message could not be written and sent; nothing reached the user",
        tell_id=tell.id,
        user_id=tell.user_id,
        conversation_id=tell.conversation_id,
        facts=[fact.kind for fact in tell.facts],
        error=str(cause),
        error_type=type(cause).__name__,
    )


def _button(link: TellLink) -> NotificationAction:
    """Attach a link as a button under the message; the live browser opens outside the app."""
    return NotificationAction(
        type=ActionType.REDIRECT,
        label=LINK_BUTTON_LABELS[link.purpose],
        style=ActionStyle.PRIMARY,
        config=ActionConfig(
            redirect=RedirectConfig(
                url=link.url, open_in_new_tab=link.purpose is LinkPurpose.LIVE_BROWSER
            )
        ),
    )


async def _write(tell: Tell) -> WrittenTell:
    """Have the comms voice write the message from the facts."""
    return await ainvoke_structured(
        WrittenTell,
        await _prompt(tell),
        label=TELL_TASK,
        config=metered_config(tell.user_id),
    )


async def _prompt(tell: Tell) -> str:
    """Render the facts, the buttons under the message and the chat they come from for the writer."""
    log_port = runtime_ports().log
    state = await log_port.state(tell.conversation_id, tell.user_id)
    turns = await turns_before(log_port, tell.conversation_id, tell.user_id, state.head + 1)
    return tell_prompt(
        facts="\n".join(fact.model_dump_json() for fact in tell.facts),
        buttons=[LINK_BUTTON_LABELS[link.purpose] for link in tell.links],
        conversation="\n".join(
            f"{turn.role}: {turn.content}" for turn in CHAT_TURNS.validate_python(turns)
        ),
    )
