"""The one way GAIA tells a user something on its own: code hands over facts, the comms voice writes it.

tell_user queues the write; the job writes the message from the facts and the
conversation they come from, then sends it through the one notify pipeline. A write
that fails is retried with backoff for a few minutes. If it never succeeds the user
gets nothing and the team is alerted: no message is ever worded by code.
"""

from app.agents.llm.client import ainvoke_structured, metered_config
from app.agents.prompts.comms_prompts import tell_prompt
from app.constants.notifications import TELL_JOB_PREFIX, TELL_TASK
from app.models.notification.notification_models import NotificationContent, NotificationRequest
from app.models.tell_models import Tell, WrittenTell
from app.services.conversation.metrics import TellOutcome, count_tell
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.turns_before import turns_before
from app.services.notification_service import notification_service
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.wide_events import log


class LinkLeftOutError(ValueError):
    """The written message left out a link the facts carry, so it cannot go."""


async def tell_user(tell: Tell) -> None:
    """Queue the write of the message; keyed by the tell, so a replayed producer tells once."""
    await enqueue_worker_job(
        await RedisPoolManager.get_pool(), TELL_TASK, tell, _job_id=f"{TELL_JOB_PREFIX}{tell.id}"
    )


async def write_and_send(tell: Tell) -> None:
    """Write the message from the facts and send it; raise when the write fails."""
    written = await _write(tell)
    await notification_service.notify(
        NotificationRequest(
            id=tell.id,
            user_id=tell.user_id,
            source=tell.source,
            channels=list(tell.channels),
            content=NotificationContent(title=written.title, body=written.message),
            details=tell.details,
            message=written.message,
            message_class=tell.message_class,
        )
    )
    count_tell(TellOutcome.SENT)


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


async def _write(tell: Tell) -> WrittenTell:
    """Have the comms voice write the message; every link must be in it."""
    written = await ainvoke_structured(
        WrittenTell,
        await _prompt(tell),
        label=TELL_TASK,
        config=metered_config(tell.user_id),
    )
    missing = [link.purpose.value for link in tell.links if link.url not in written.message]
    if missing:
        raise LinkLeftOutError(f"the written message left out the links for {missing}")
    return written


async def _prompt(tell: Tell) -> str:
    """Render the facts, the links and the chat they come from for the writer."""
    log_port = runtime_ports().log
    state = await log_port.state(tell.conversation_id, tell.user_id)
    turns = await turns_before(log_port, tell.conversation_id, tell.user_id, state.head + 1)
    return tell_prompt(
        facts="\n".join(fact.model_dump_json() for fact in tell.facts),
        links="\n".join(f"{link.purpose.value}: {link.url}" for link in tell.links),
        conversation="\n".join(f"{turn['role']}: {turn['content']}" for turn in turns),
    )
