"""The public "What stopped you?" answer pages.

No login: the link's random token is the only credential, and it can do one
thing, record one answer. A GET only renders the page, so a mail scanner that
opens every link records nothing; the button's POST records.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse

from app.constants.email import CONTACT_EMAIL
from app.db.repositories.why_left import why_left_repository
from app.schemas.errors import NON_JSON_ROUTE_ERROR_RESPONSES
from app.services.email import render_email_template
from app.services.nurture.why_left import ANSWER_LABELS, record_why_left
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
        content=render_email_template(_PAGE_TEMPLATE, contact_email=CONTACT_EMAIL, **context),
        status_code=status_code,
    )


@router.get("/{token}", response_class=HTMLResponse, responses=_PAGE_RESPONSES)
async def confirm_why_left(token: str, reason: Annotated[WhyLeftReason, Query()]) -> HTMLResponse:
    """Show the picked answer with a button to send it; records nothing."""
    log.set(nurture={"operation": "why_left_confirm", "why_left": reason.value})
    if await why_left_repository.get_by_token(token) is None:
        return _page(status_code=404, invalid=True)
    return _page(answer=ANSWER_LABELS[reason])


@router.post("/{token}", response_class=HTMLResponse, responses=_PAGE_RESPONSES)
async def send_why_left(token: str, reason: Annotated[WhyLeftReason, Query()]) -> HTMLResponse:
    """Record the answer once and thank the person."""
    log.set(nurture={"operation": "why_left_record", "why_left": reason.value})
    stored = await why_left_repository.get_by_token(token)
    if stored is None:
        return _page(status_code=404, invalid=True)
    await record_why_left(token, reason)
    return _page(thanks=True, payment_failed=reason is WhyLeftReason.PAYMENT_FAILED)
