"""ARQ worker task for Gmail email memory processing."""

from app.agents.memory.email_processor import GmailProcessingStats, process_gmail_to_memory
from app.constants.log_tags import LogTag
from app.constants.timeline import Why
from app.models.timeline_models import Outcome, done, failed as failure, nothing
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log


async def process_gmail_emails_to_memory(ctx: ArqJobContext, user_id: str) -> Outcome:  # noqa: ARG001 -- ARQ injects ctx positionally into every registered task
    """Process a user's Gmail emails into memories."""
    log.set(user_id=user_id)
    result: GmailProcessingStats = await process_gmail_to_memory(user_id)

    if result.get("already_processed", False):
        log.info(f"{LogTag.WORKER} Gmail emails already processed", user_id=user_id)
        return nothing(Why.ALREADY_HANDLED)

    total = result.get("total", 0)
    successful = result.get("successful", 0)
    failed = result.get("failed", 0)
    processing_complete = result.get("processing_complete", False)
    log.set(total=total, successful=successful, failed=failed)

    if processing_complete:
        log.info(
            f"{LogTag.WORKER} Gmail email processing completed",
            user_id=user_id,
            successful=successful,
            total=total,
        )
        return done(emails=total, read=successful)
    log.warning(
        f"{LogTag.WORKER} Gmail email processing incomplete",
        user_id=user_id,
        failed_count=failed,
    )
    return failure(Why.OUR_ERROR, f"{failed} of {total} emails could not be read")
