"""The "What stopped you?" answer: its link, and recording it once per person."""

from collections.abc import Mapping
from datetime import UTC, datetime

from app.constants.nurture import WHY_LEFT_PATH
from app.db.repositories.why_left import why_left_repository
from app.services.analytics_service import capture
from shared.py.analytics import Dedupe, UserId
from shared.py.analytics.catalog.onboarding import NurtureReasonGiven, WhyLeftReason
from shared.py.wide_events import log

#: The answers in the words the email's buttons and the confirm page use.
ANSWER_LABELS: Mapping[WhyLeftReason, str] = {
    WhyLeftReason.TOO_EXPENSIVE: "Too expensive",
    WhyLeftReason.UNSURE_WHAT_IT_DOES: "Didn't get what it does",
    WhyLeftReason.PAYMENT_FAILED: "The payment broke",
    WhyLeftReason.JUST_LOOKING: "Just looking",
}


def why_left_url(host: str, token: str, reason: WhyLeftReason) -> str:
    """Return the link that opens the confirm page for one answer."""
    return f"{host}{WHY_LEFT_PATH}/{token}?reason={reason.value}"


async def record_why_left(token: str, reason: WhyLeftReason) -> None:
    """Store the first answer given under token; a later one changes nothing."""
    user_id = await why_left_repository.record_answer(token, reason)
    if user_id is None:
        return
    log.set(user={"id": user_id}, nurture={"why_left": reason.value})
    capture(
        UserId(user_id),
        NurtureReasonGiven(reason=reason),
        Dedupe(key="why_left", occurred_at=datetime.now(UTC)),
    )
