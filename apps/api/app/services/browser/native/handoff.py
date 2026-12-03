"""Hand one step of the live browser to the user, and settle it when they answer.

browser_handoff only shows the card and records the handoff on the browser's
record: the executor's run then ends with an ask, and the browser waits on the
user as long as an ask may (store.py). Their Done on the card settles it here,
a reply in chat when the run it starts reaches the browser (live.py); either
way a normal executor run carries on on the same browser. A Stop on the card is
a Stop of the conversation, which releases it. A sign-in the user finishes is
saved for that site when the browser is released.
"""

from __future__ import annotations

import uuid

from app.config.settings import settings
from app.constants.browser import (
    HandoffDecision,
    HandoffMode,
    HandoffStatus,
    SensitiveCategory,
)
from app.constants.browser_native import (
    BROWSER_NATIVE_HANDOFF_ID_SEPARATOR,
    HANDOFF_ASKED,
    NativeHandoffKind,
)
from app.models.chat_models import SourceCategory
from app.schemas.browser import BrowserHandoffSnapshot
from app.services.browser.live_view import create_live_view_link
from app.services.browser.native.cards import show_handoff
from app.services.browser.native.live import NativeBrowser, update_record
from app.services.browser.native.store import NativeBrowserRecord, PendingHandoff
from app.services.browser.session import save_open_logins

_CATEGORY: dict[NativeHandoffKind, SensitiveCategory] = {
    NativeHandoffKind.SIGN_IN: SensitiveCategory.CREDENTIALS,
    NativeHandoffKind.VERIFICATION: SensitiveCategory.NONE,
    NativeHandoffKind.PAYMENT: SensitiveCategory.PAYMENT,
    NativeHandoffKind.CAPTCHA: SensitiveCategory.NONE,
}


def handoff_session(handoff_id: str) -> str:
    """Return the session a handoff was asked on: the part of its id before the separator."""
    return handoff_id.rpartition(BROWSER_NATIVE_HANDOFF_ID_SEPARATOR)[0]


async def hand_over(
    browser: NativeBrowser, reason: str, kind: NativeHandoffKind, mode: HandoffMode
) -> str:
    """Show the user the handoff card for reason, record it as waiting on them, and tell the executor to end with an ask."""
    owner = browser.owner
    category = _CATEGORY[kind] if mode is HandoffMode.TAKE_OVER else SensitiveCategory.NONE
    session_id = browser.host.session_id
    handoff_id = f"{session_id}{BROWSER_NATIVE_HANDOFF_ID_SEPARATOR}{uuid.uuid4().hex}"
    url = await browser.driver.url()
    if category is SensitiveCategory.CREDENTIALS:
        # Asked to sign in here, so no login is held for this site yet.
        browser.host.forget_login(url)
    on_bot = (
        owner.source is not None and SourceCategory.from_source(owner.source) is SourceCategory.BOT
    )
    browser.record.handoff = PendingHandoff(
        handoff_id=handoff_id, category=category, mode=mode, url=url, asked_by=owner.stream_id
    )
    await browser.touch()
    show_handoff(
        browser,
        BrowserHandoffSnapshot(
            handoff_id=handoff_id,
            category=category,
            mode=mode,
            reason=reason,
            session_id=session_id,
            status=HandoffStatus.PENDING,
            saves_login=category is SensitiveCategory.CREDENTIALS
            and settings.BROWSER_PERSIST_LOGINS,
            live_view_url=(
                await create_live_view_link(session_id, owner.user_id, handoff_id)
                if on_bot and mode is HandoffMode.TAKE_OVER
                else None
            ),
        ),
    )
    return HANDOFF_ASKED


async def settle_handoff(
    conversation_id: str, handoff_id: str, decision: HandoffDecision
) -> HandoffStatus | None:
    """Settle the browser's waiting handoff with decision; None when the browser no longer waits on it."""

    def settle(record: NativeBrowserRecord) -> tuple[HandoffStatus, NativeBrowserRecord] | None:
        if record.handoff is None or record.handoff.handoff_id != handoff_id:
            return None
        return record.settle_handoff(decision), record

    settled = await update_record(conversation_id, settle)
    if settled is None:
        return None
    status, record = settled
    await save_open_logins(record.host, record.user_id)
    return status
