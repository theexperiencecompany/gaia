"""The answer to a sign-in made on the user's phone, from GAIA's app or from a texted link."""

from __future__ import annotations

from fastapi import HTTPException, status

from app.constants.browser import (
    BROWSER_HANDOFF_GONE_DETAIL,
    BROWSER_HANDOFF_NOT_OWNED_DETAIL,
    BROWSER_LOGIN_KEPT_DETAIL,
)
from app.schemas.browser import HandoffDecisionResponse, SiteLoginRequest
from app.services.browser.exceptions import (
    BrowserClosedLoginKept,
    BrowserHandoffNotOwned,
    SiteLoginRefused,
)
from app.services.browser.site_login import finish_sign_in
from shared.py.wide_events import log


async def settle_phone_sign_in(
    handoff_id: str, user_id: str, login: SiteLoginRequest
) -> HandoffDecisionResponse:
    """Sign the waiting browser in with login and carry on, or raise the HTTP error that says why not."""
    try:
        resolved = await finish_sign_in(handoff_id, user_id, login)
    except BrowserHandoffNotOwned as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=BROWSER_HANDOFF_NOT_OWNED_DETAIL
        ) from exc
    except BrowserClosedLoginKept as exc:
        raise HTTPException(
            status_code=status.HTTP_410_GONE, detail=BROWSER_LOGIN_KEPT_DETAIL
        ) from exc
    except SiteLoginRefused as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    if resolved is None:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=BROWSER_HANDOFF_GONE_DETAIL)
    log.set(browser={"handoff_status": resolved.value})
    log.audit("signed GAIA's browser in from the phone", actor=user_id, handoff_id=handoff_id)
    return HandoffDecisionResponse(handoff_id=handoff_id, status=resolved)
