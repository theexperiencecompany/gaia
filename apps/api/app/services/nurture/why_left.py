"""The "What stopped you?" answer: its link, and recording it once per person."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from app.constants.nurture import WHY_LEFT_PATH
from app.db.repositories.why_left import why_left_repository
from app.db.unit_of_work import unit_of_work
from app.services.analytics_service import capture
from app.services.notification.unsubscribe import stop_all_emails
from shared.py.analytics import Dedupe, UserId
from shared.py.analytics.catalog.notifications import NotificationUnsubscribed
from shared.py.analytics.catalog.onboarding import NurtureReasonGiven, WhyLeftReason
from shared.py.wide_events import log


@dataclass(frozen=True)
class Answer:
    """One choice in the email: what they tap, and what tapping it gets them."""

    label: str
    leads_to: str
    quiet: bool = False


ANSWERS: Mapping[WhyLeftReason, Answer] = {
    WhyLeftReason.TOO_EXPENSIVE: Answer(
        "It costs too much", "See the yearly price, or get 40% off as a student"
    ),
    WhyLeftReason.UNSURE_WHAT_IT_DOES: Answer("I'm not sure what it does", "See it work"),
    WhyLeftReason.PAYMENT_FAILED: Answer(
        "The payment didn't go through", "Try again, or I'll fix it with you"
    ),
    WhyLeftReason.NOT_NOW: Answer("Not now", "No more emails from me", quiet=True),
}


def why_left_url(host: str, token: str, reason: WhyLeftReason) -> str:
    """Return the link that opens the confirm page for one answer."""
    return f"{host}{WHY_LEFT_PATH}/{token}?reason={reason.value}"


@unit_of_work
async def _save_answer(token: str, user_id: str, reason: WhyLeftReason) -> bool:
    """Commit the press together; True when this is the person's first answer."""
    # On the press, not the first answer: someone who answered before can still say stop.
    if reason is WhyLeftReason.NOT_NOW:
        await stop_all_emails(user_id)
    return await why_left_repository.record_answer(token, reason) is not None


async def record_why_left(token: str, user_id: str, reason: WhyLeftReason) -> None:
    """Store the first answer given under token, and stop the emails on "Not now"."""
    first = await _save_answer(token, user_id, reason)
    user = UserId(user_id)
    log.set(user={"id": user_id}, nurture={"why_left": reason.value, "first_answer": first})
    if reason is WhyLeftReason.NOT_NOW:
        capture(user, NotificationUnsubscribed())
    if first:
        capture(
            user,
            NurtureReasonGiven(reason=reason),
            Dedupe(key="why_left", occurred_at=datetime.now(UTC)),
        )
