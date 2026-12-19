"""A support request's emails, one ARQ job each, retried until the provider takes them."""

from collections.abc import Awaitable, Callable
from functools import partial

from arq import Retry

from app.constants.email import SUPPORT_EMAIL_RETRY_DELAY
from app.db.repositories.support_requests import support_request_repository
from app.models.support_models import SupportEmailNotification
from app.services.email import send_support_team_notification, send_support_to_user_email
from app.workers.task_envelope import RETRY_BACKOFF_BASE, ArqJobContext
from shared.py.wide_events import log


async def _send_request_email(
    ctx: ArqJobContext,
    request_id: str,
    send: Callable[[SupportEmailNotification], Awaitable[None]],
) -> str:
    """Send one email of a stored request, deferring a retry when the provider refuses it.

    The row is read at send time, so the email carries what was stored, attachments included.
    The send's idempotency key stops a retry of a send that landed from mailing twice.
    """
    request = await support_request_repository.get(request_id)
    if request is None:
        raise LookupError(f"support request {request_id} is not stored")
    log.set(ticket_id=request.ticket_id)
    notification = SupportEmailNotification(
        user_name=request.user_name or "User",
        user_email=request.user_email,
        ticket_id=request.ticket_id,
        type=request.type,
        title=request.title,
        description=request.description,
        created_at=request.created_at,
        attachments=request.attachments,
    )
    try:
        await send(notification)
    except Exception as e:
        # Broad on purpose: whatever the provider or the template raised, Retry re-raises it
        # and SUPPORT_EMAIL_MAX_TRIES bounds the chain.
        defer = SUPPORT_EMAIL_RETRY_DELAY * RETRY_BACKOFF_BASE ** (ctx.get("job_try", 1) - 1)
        log.warning(
            "support.email_retry",
            ticket_id=request.ticket_id,
            error=str(e),
            error_type=type(e).__name__,
            defer_seconds=defer.total_seconds(),
        )
        raise Retry(defer=defer) from e
    return f"sent {request.ticket_id}"


async def send_support_team_email(ctx: ArqJobContext, request_id: str, support_email: str) -> str:
    """Tell one support address about a new request."""
    return await _send_request_email(
        ctx, request_id, partial(send_support_team_notification, support_email=support_email)
    )


async def send_support_user_email(ctx: ArqJobContext, request_id: str) -> str:
    """Confirm to the requester that their request arrived."""
    return await _send_request_email(ctx, request_id, send_support_to_user_email)
