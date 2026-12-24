"""The "What stopped you?" answer: its link, and recording it once per person."""

from collections.abc import Mapping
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

#: The answers in the words the email's links use.
ANSWER_LABELS: Mapping[WhyLeftReason, str] = {
    WhyLeftReason.TOO_EXPENSIVE: "It costs too much",
    WhyLeftReason.UNSURE_WHAT_IT_DOES: "I'm not sure what it does",
    WhyLeftReason.PAYMENT_FAILED: "The payment didn't go through",
    WhyLeftReason.NOT_NOW: "Not now, stop emailing me",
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
