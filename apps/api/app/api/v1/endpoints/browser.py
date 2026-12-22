"""Browser handoff, live-view token, task history and saved-login endpoints (authenticated, same-origin).

Handoff: when the executor hands a step to the user, the card's Done/Stop
buttons POST here: Done is sent to the conversation as the user's message,
which starts the executor's next run on the same browser; Stop stops the
conversation, which releases the browser (handoff_buttons.py).

Live-view token: the live view itself is served at ``/browser/live/{id}``
(``endpoints/browser_live_view.py``). The chat card fetches a short-lived ``?t=``
takeover token here and opens the live-view socket and full-page link with it.
"""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from playwright.sync_api import StorageState

from app.api.v1.dependencies.oauth_dependencies import get_user_id
from app.config.settings import settings
from app.constants.browser import (
    BROWSER_HANDOFF_GONE_DETAIL,
    BROWSER_HANDOFF_NOT_OWNED_DETAIL,
    BROWSER_IMPORT_TOKEN_TTL_SECONDS,
    BROWSER_LOGIN_KEPT_DETAIL,
)
from app.constants.log_tags import LogTag
from app.schemas.browser import (
    BrowserImportRequest,
    BrowserImportResponse,
    BrowserLoginResponse,
    BrowserTaskResponse,
    HandoffDecisionRequest,
    HandoffDecisionResponse,
    ImportTokenResponse,
    LiveViewTokenResponse,
    SiteLoginRequest,
)
from app.services.analytics_service import capture
from app.services.browser import registry
from app.services.browser.exceptions import (
    BrowserClosedLoginKept,
    BrowserHandoffNotOwned,
    SiteLoginRefused,
)
from app.services.browser.handoff_buttons import decide_handoff_by_button
from app.services.browser.import_token import consume_import_token, mint_import_token
from app.services.browser.profiles import forget_saved_login, list_saved_logins
from app.services.browser.site_login import finish_sign_in
from app.services.browser.storage_persistence import import_browser_profile
from app.services.browser.takeover_token import TAKEOVER_TOKEN_TTL_SECONDS, create_takeover_token
from app.services.browser.tasks import delete_browser_task, list_browser_tasks
from shared.py.analytics import UserId
from shared.py.analytics.catalog.browser import BrowserImportTokenMinted, BrowserLoginsImported
from shared.py.wide_events import log

router = APIRouter(prefix="/browser", tags=["Browser"])


@router.post("/handoffs/{handoff_id}/decision")
async def decide_browser_handoff(
    handoff_id: str,
    payload: HandoffDecisionRequest,
    user_id: Annotated[str, Depends(get_user_id)],
) -> HandoffDecisionResponse:
    """Continue (user finished the step in live-view) or cancel a browser handoff."""
    log.set(
        user={"id": user_id}, browser={"handoff_id": handoff_id, "decision": payload.decision.value}
    )
    try:
        resolved = await decide_handoff_by_button(
            handoff_id, payload.decision, user_id, payload.message
        )
    except BrowserHandoffNotOwned as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=BROWSER_HANDOFF_NOT_OWNED_DETAIL
        ) from exc
    if resolved is None:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=BROWSER_HANDOFF_GONE_DETAIL)
    log.set(browser={"handoff_status": resolved.value})
    return HandoffDecisionResponse(handoff_id=handoff_id, status=resolved)


@router.post("/handoffs/{handoff_id}/login")
async def finish_handoff_sign_in(
    handoff_id: str,
    payload: SiteLoginRequest,
    user_id: Annotated[str, Depends(get_user_id)],
) -> HandoffDecisionResponse:
    """Sign the waiting browser in with a login the user made on their phone, and carry on."""
    log.set(user={"id": user_id}, browser={"handoff_id": handoff_id, "operation": "phone_sign_in"})
    try:
        resolved = await finish_sign_in(
            handoff_id,
            user_id,
            payload.url,
            cast(StorageState, payload.model_dump(by_alias=True, include={"cookies", "origins"})),
        )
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
    return HandoffDecisionResponse(handoff_id=handoff_id, status=resolved)


@router.get("/sessions/{session_id}/live-view-token", response_model=LiveViewTokenResponse)
async def get_live_view_token(
    session_id: str,
    user_id: Annotated[str, Depends(get_user_id)],
) -> LiveViewTokenResponse:
    """Mint a short-lived takeover token the web card carries on its live-view
    socket and full-page link, so neither depends on the session cookie."""
    log.set(
        user={"id": user_id}, browser={"session_id": session_id, "operation": "live_view_token"}
    )

    owner = await registry.session_owner(session_id)
    if owner is None or owner != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this session"
        )

    token = create_takeover_token(session_id, user_id)
    log.info(f"{LogTag.BROWSER} browser live view token issued")
    return LiveViewTokenResponse(token=token, expires_in=TAKEOVER_TOKEN_TTL_SECONDS)


@router.get("/tasks", response_model=list[BrowserTaskResponse])
async def list_browser_tasks_endpoint(
    user_id: Annotated[str, Depends(get_user_id)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[BrowserTaskResponse]:
    """The user's browser task history (settings), newest first, with recap URLs."""
    log.set(user={"id": user_id}, browser={"operation": "list_tasks"})
    tasks = await list_browser_tasks(user_id, limit=limit)
    log.set(browser={"result_count": len(tasks)})
    return tasks


@router.delete("/tasks/{task_id}", status_code=204)
async def delete_browser_task_endpoint(
    task_id: str,
    user_id: Annotated[str, Depends(get_user_id)],
) -> None:
    """Remove one task from the user's browser history."""
    log.set(user={"id": user_id}, browser={"operation": "delete_task", "task_id": task_id})
    await delete_browser_task(user_id, task_id)


@router.get("/logins", response_model=list[BrowserLoginResponse])
async def list_browser_logins_endpoint(
    user_id: Annotated[str, Depends(get_user_id)],
) -> list[BrowserLoginResponse]:
    """Domains the user has a saved browser login for (never the encrypted state)."""
    log.set(user={"id": user_id}, browser={"operation": "list_logins"})
    logins = await list_saved_logins(user_id)
    log.audit(
        "browser logins listed",
        actor=user_id,
        resource="browser/logins",
        count=len(logins),
    )
    return logins


@router.delete("/logins/{domain}", status_code=204)
async def forget_browser_login_endpoint(
    domain: str,
    user_id: Annotated[str, Depends(get_user_id)],
) -> None:
    """Forget the saved login for one domain."""
    log.set(user={"id": user_id}, browser={"operation": "forget_login", "domain": domain})
    await forget_saved_login(user_id, domain)
    log.audit(
        "browser login forgotten",
        actor=user_id,
        resource=domain,
    )


@router.delete("/logins", status_code=204)
async def clear_browser_logins_endpoint(
    user_id: Annotated[str, Depends(get_user_id)],
) -> None:
    """Forget every saved browser login for the user."""
    log.set(user={"id": user_id}, browser={"operation": "clear_logins"})
    await forget_saved_login(user_id, None)
    log.audit(
        "browser logins cleared",
        actor=user_id,
        resource="browser/logins",
    )


@router.post("/import/token", response_model=ImportTokenResponse)
async def mint_browser_import_token(
    user_id: Annotated[str, Depends(get_user_id)],
) -> ImportTokenResponse:
    """Mint the short-lived, single-use code the local ``gaia connect`` CLI
    presents to upload this user's browser profile. Authorised by the web
    session; the CLI, which has no cookie, authenticates with the returned code."""
    log.set(user={"id": user_id}, browser={"operation": "mint_import_token"})
    token = await mint_import_token(user_id)
    log.info(f"{LogTag.BROWSER} Minted browser import token", user={"id": user_id})
    capture(UserId(user_id), BrowserImportTokenMinted())
    return ImportTokenResponse(token=token, expires_in_seconds=BROWSER_IMPORT_TOKEN_TTL_SECONDS)


def _client_ip(request: Request) -> str | None:
    """Best-effort client IP: the first hop of ``X-Forwarded-For`` when set by the
    proxy, else the direct peer. None when neither is available."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip() or None
    return request.client.host if request.client else None


@router.post("/import", response_model=BrowserImportResponse)
async def import_browser_sessions(
    payload: BrowserImportRequest, request: Request
) -> BrowserImportResponse:
    """Receive a browser profile from the local CLI and store it as saved logins.

    Authenticated by the single-use import code, not a session cookie — the CLI
    runs outside the browser. The uploaded storage_state is split per host and
    encrypted at rest by the same store that seeds every future task."""
    user_id = await consume_import_token(payload.token)
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Import code invalid, expired, or already used",
        )
    if not settings.BROWSER_PERSIST_LOGINS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Browser login persistence is disabled",
        )
    log.set(user={"id": user_id})
    state = cast(
        StorageState,
        {
            "cookies": [c.model_dump(by_alias=True) for c in payload.cookies],
            "origins": [o.model_dump(by_alias=True) for o in payload.origins],
        },
    )
    imported = await import_browser_profile(
        user_id,
        state,
        source_browser=payload.source_browser,
        source_ip=_client_ip(request),
    )
    # Explicit id: the CLI authenticates with the single-use code, so this route
    # is excluded from the session auth that sets the PostHog request context.
    capture(
        UserId(user_id),
        BrowserLoginsImported(
            host_count=len(imported),
            cookie_count=len(payload.cookies),
            source_browser=payload.source_browser,
        ),
    )
    return BrowserImportResponse(
        imported=[
            BrowserLoginResponse(
                domain=host,
                updated_at=None,
                expires_at=None,
                source=None,
                source_browser=None,
                source_ip=None,
            )
            for host, _ in imported
        ],
        host_count=len(imported),
        cookie_count=len(payload.cookies),
    )
