"""Emails a stored support request: to each support address, then the requester's confirmation."""

from app.db.repositories.support_requests import support_request_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.models.outbox_models import SupportEmails
from app.models.support_models import SupportEmailNotification
from app.services.email.senders import send_support_team_notification, send_support_to_user_email


@unit_of_work
async def send_support_emails(owed: SupportEmails) -> None:
    """Send the request's emails; each is keyed by ticket and recipient, so running twice sends once.

    The row is read here, so the emails carry what was stored, attachments included.
    """
    request = await support_request_repository.get(owed.request_id)
    if request is None:
        raise LookupError(f"support request {owed.request_id} is not stored")
    account = await user_repository.get(request.user_id) if request.user_id else None
    notification = SupportEmailNotification(
        user_name=request.user_name or "User",
        user_email=request.user_email,
        is_account_email=account is not None and account.email == request.user_email,
        ticket_id=request.ticket_id,
        type=request.type,
        title=request.title,
        description=request.description,
        created_at=request.created_at,
        attachments=request.attachments,
    )
    for support_email in owed.support_emails:
        await send_support_team_notification(notification, support_email)
    await send_support_to_user_email(notification, user_id=request.user_id)
