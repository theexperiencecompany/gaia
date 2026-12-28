"""The job that writes a message from facts and sends it, retried with backoff while the write fails."""

from arq import Retry

from app.constants.notifications import TELL_MAX_TRIES, TELL_RETRY_DELAY
from app.constants.timeline import Why
from app.models.tell_models import Tell
from app.models.timeline_models import Outcome, done, failed, nothing, refused
from app.services.account_deletion.lock import is_being_deleted
from app.services.conversation.metrics import TellOutcome
from app.services.conversation.tell import write_and_send
from app.services.conversation.tell_writer import report_tell_failed
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log


async def tell_user_job(ctx: ArqJobContext, tell: Tell) -> Outcome:
    """Write and send the tell; after the last failed write alert the team and send the asks in their own words."""
    log.set(tell_id=tell.id, facts=[fact.kind for fact in tell.facts])
    if await is_being_deleted(tell.user_id):
        return refused(Why.ACCOUNT_LEAVING)
    try:
        outcome = await write_and_send(tell)
    except Exception as e:  # any failed write is the model being down: retried, then alerted
        job_try = ctx["job_try"]
        if job_try < TELL_MAX_TRIES:
            raise Retry(defer=TELL_RETRY_DELAY * 2 ** (job_try - 1)) from e
        report_tell_failed(tell, e)
        # The writer is down, not the ask: it still reaches the user in the run's own words.
        outcome = await write_and_send(tell, fallback=True)
        log.set(tell_fallback=True)
    log.set(tell_outcome=outcome.value)
    match outcome:
        case TellOutcome.SENT:
            return done()
        case TellOutcome.HELD:
            return nothing(Why.QUIET_HOURS)
        case TellOutcome.FAILED:
            return failed(Why.SERVICE_REJECTED, "no chat app or phone took it")
