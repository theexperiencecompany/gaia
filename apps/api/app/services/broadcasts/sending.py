"""Sends every started broadcast a little at a time, leaving room for the email people wait for."""

from datetime import UTC, datetime
from html import escape

from app.constants.broadcasts import (
    EMAILS_PER_DAY,
    EMAILS_PER_RUN,
    NAME_SLOT,
    NAMELESS,
    RESERVED_PER_DAY,
    UNSUBSCRIBE_SLOT,
    BroadcastStatus,
    RecipientStatus,
)
from app.constants.email import BROADCAST_SENDER, CONTACT_EMAIL, EmailKind, EmailTopic
from app.db.repositories.broadcasts import broadcast_repository
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.models.broadcast_models import BroadcastDocument
from app.models.email_models import EmailMessage
from app.models.user_models import UserDocument
from app.services.email import send_email
from app.services.notification.unsubscribe import build_unsubscribe_url
from app.utils.timezone import utc_midnight
from app.utils.user_display import display_first_name
from shared.py.wide_events import log


async def run_broadcasts() -> int:
    """Owe the next emails of every broadcast that is sending; return how many people were settled."""
    settled = 0
    for broadcast_id in await broadcast_repository.sending_ids():
        settled += await _send_some(broadcast_id)
    return settled


@unit_of_work
async def _send_some(broadcast_id: str) -> int:
    """Settle the next people of one broadcast, all in one commit, and finish it after the last."""
    broadcast = await broadcast_repository.lock_sending(broadcast_id)
    if broadcast is None:
        return 0
    room = await _room_today(broadcast)
    if room < 1:
        return 0
    waiting = await broadcast_repository.next_waiting(broadcast, room)
    found = await user_repository.find_by_ids([person.user_id for person in waiting])
    users = {user.id: user for user in found}
    for person in waiting:
        user = users.get(person.user_id)
        owed = person.fits and user is not None and await send_broadcast(broadcast, user)
        status = RecipientStatus.OWED if owed else RecipientStatus.SKIPPED
        await broadcast_repository.settle(broadcast_id, person.user_id, status)
    if not await broadcast_repository.anyone_waiting(broadcast_id):
        await broadcast_repository.move(
            broadcast_id, BroadcastStatus.SENT, from_=[BroadcastStatus.SENDING]
        )
    log.info("broadcast.sent_some", broadcast=broadcast.key, people=len(waiting))
    return len(waiting)


async def _room_today(broadcast: BroadcastDocument) -> int:
    """Return how many more this run may owe: the broadcast's own pace, and what is left of the day."""
    today = utc_midnight(datetime.now(UTC).date())
    own = broadcast.per_day - await broadcast_repository.owed_since(broadcast.id, today)
    shared = EMAILS_PER_DAY - RESERVED_PER_DAY - await outbox_repository.emails_using_day(today)
    return min(EMAILS_PER_RUN, own, shared)


async def send_broadcast(
    broadcast: BroadcastDocument, user: UserDocument, *, test: bool = False
) -> bool:
    """Owe one person their copy; False when they turned news off or cannot be mailed."""
    filled = {
        UNSUBSCRIBE_SLOT: build_unsubscribe_url(user.id, EmailTopic.NEWS),
        NAME_SLOT: escape(display_first_name(user) or NAMELESS),
    }
    html = broadcast.html
    for slot, value in filled.items():
        html = html.replace(slot, value)
    message = EmailMessage(
        sender=BROADCAST_SENDER,
        to=[user.email],
        subject=f"[Test] {broadcast.subject}" if test else broadcast.subject,
        html=html,
        reply_to=CONTACT_EMAIL,
    )
    if not test:
        message.idempotency_key = f"broadcast:{broadcast.id}:{user.id}"
    return await send_email(message, kind=EmailKind.NEWS, user_id=user.id, step=broadcast.key)
