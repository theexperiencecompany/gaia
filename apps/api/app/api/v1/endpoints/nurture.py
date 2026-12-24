"""The public "What stopped you?" answer pages.

No login: the link's random token is the only credential, and it can do one
thing, record one answer. A GET only renders the page, so a mail scanner that
opens every link records nothing; the button's POST records.
"""

from typing import Annotated, Any, assert_never

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse

from app.config.settings import settings
from app.constants.email import CONTACT_EMAIL
from app.db.repositories.why_left import why_left_repository
from app.models.payment_models import PlanDuration
from app.schemas.errors import NON_JSON_ROUTE_ERROR_RESPONSES
from app.services.email import render_email_template
from app.services.nurture.why_left import ANSWERS, record_why_left
from app.services.payments.payment_service import payment_service
from app.utils.money import price_label
from shared.py.analytics.catalog.onboarding import WhyLeftReason
from shared.py.wide_events import log

router = APIRouter(prefix="/nurture/why-left", tags=["Nurture"])

_PAGE_TEMPLATE = "why_left_page.html"
_PAGE_RESPONSES: dict[int | str, dict[str, Any]] = {
    **NON_JSON_ROUTE_ERROR_RESPONSES,
    404: {"description": "Unknown link", "content": {"text/html": {"schema": {"type": "string"}}}},
}


def _page(*, status_code: int = 200, **context: object) -> HTMLResponse:
    return HTMLResponse(
        content=render_email_template(_PAGE_TEMPLATE, **context),
        status_code=status_code,
    )


async def _what_it_leads_to(reason: WhyLeftReason) -> HTMLResponse:
    """Return the thank-you page for one answer: its words and the one link onward."""
    onboarding_url = f"{settings.FRONTEND_URL}/onboarding"
    match reason:
        case WhyLeftReason.TOO_EXPENSIVE:
            yearly = await payment_service.get_pro_plan(PlanDuration.YEARLY)
            monthly = await payment_service.get_pro_plan(PlanDuration.MONTHLY)
            return _page(
                message=(
                    f"Paid yearly it is {price_label(yearly.amount, yearly.currency)}. "
                    f"Paid monthly it is {price_label(monthly.amount, monthly.currency)} a month."
                ),
                note="Student? Email me from your school address and I'll send you 40% off.",
                contact_email=CONTACT_EMAIL,
                mail_subject="Student discount",
                link_url=onboarding_url,
                link_label="See the plans",
            )
        case WhyLeftReason.UNSURE_WHAT_IT_DOES:
            return _page(
                message="Here it is doing real work. Reply to my email if something is still unclear.",
                link_url=settings.FRONTEND_URL,
                link_label="See it work",
            )
        case WhyLeftReason.PAYMENT_FAILED:
            return _page(
                message=(
                    "Sorry about that. Try again, and if it fails, reply to my email or write to "
                    "my address below and I'll fix it with you."
                ),
                contact_email=CONTACT_EMAIL,
                link_url=onboarding_url,
                link_label="Try again",
            )
        case WhyLeftReason.NOT_NOW:
            return _page(message="Done. No more emails from me.")
        case _:
            assert_never(reason)


@router.get("/{token}", response_class=HTMLResponse, responses=_PAGE_RESPONSES)
async def confirm_why_left(token: str, reason: Annotated[WhyLeftReason, Query()]) -> HTMLResponse:
    """Show the picked answer with a button to send it; records nothing."""
    log.set(nurture={"operation": "why_left_confirm", "why_left": reason.value})
    if await why_left_repository.get_by_token(token) is None:
        return _page(status_code=404, invalid=True)
    return _page(answer=ANSWERS[reason])


@router.post("/{token}", response_class=HTMLResponse, responses=_PAGE_RESPONSES)
async def send_why_left(token: str, reason: Annotated[WhyLeftReason, Query()]) -> HTMLResponse:
    """Record the first answer, act on the one pressed, and show where it leads."""
    log.set(nurture={"operation": "why_left_record", "why_left": reason.value})
    stored = await why_left_repository.get_by_token(token)
    if stored is None:
        return _page(status_code=404, invalid=True)
    await record_why_left(token, stored.user_id, reason)
    return await _what_it_leads_to(reason)
