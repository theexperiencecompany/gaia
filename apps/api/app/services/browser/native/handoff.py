"""Hand one step of the live browser to the user, and wait until they say it is done.

The handoff record (handoff.py) is what comms' browser_step_done answers from
the chat and stop_browser_task cancels. A sign-in the user finishes is saved
for that site when the browser is released.
"""

from __future__ import annotations

import asyncio
import uuid

from app.config.settings import settings
from app.constants.browser import HandoffMode, HandoffStatus, SensitiveCategory
from app.constants.browser_native import (
    HANDOFF_COMPLETED,
    HANDOFF_COMPLETED_WITH_NOTE,
    HANDOFF_NOT_COMPLETED,
    HANDOFF_REDIRECTED,
    HANDOFF_STOPPED,
    NativeHandoffKind,
)
from app.models.chat_models import SourceCategory
from app.schemas.browser import BrowserHandoffSnapshot, NewHandoff
from app.services.browser.handoff import (
    await_handoff,
    cancel_handoff,
    create_pending_handoff,
    reply_address,
)
from app.services.browser.live_view import create_live_view_link
from app.services.browser.native.cards import show_handoff
from app.services.browser.native.live import NativeBrowser

_CATEGORY: dict[NativeHandoffKind, SensitiveCategory] = {
    NativeHandoffKind.SIGN_IN: SensitiveCategory.CREDENTIALS,
    NativeHandoffKind.VERIFICATION: SensitiveCategory.NONE,
    NativeHandoffKind.PAYMENT: SensitiveCategory.PAYMENT,
}


async def hand_over(browser: NativeBrowser, reason: str, kind: NativeHandoffKind) -> str:
    """Show the user a live view for reason, wait for their word, and say what they did."""
    owner = browser.owner
    category = _CATEGORY[kind]
    handoff_id = uuid.uuid4().hex
    url = await browser.driver.url()
    if category is SensitiveCategory.CREDENTIALS:
        # Asked to sign in here, so no login is held for this site yet.
        browser.host.forget_login(url)
    await create_pending_handoff(
        handoff_id,
        NewHandoff(
            user_id=owner.user_id,
            conversation_id=owner.conversation_id,
            reason=reason,
            reply_to=reply_address(owner.conversation_id, owner.user_id, owner.source),
        ),
    )
    on_bot = (
        owner.source is not None and SourceCategory.from_source(owner.source) is SourceCategory.BOT
    )
    card = BrowserHandoffSnapshot(
        handoff_id=handoff_id,
        category=category,
        mode=HandoffMode.TAKE_OVER,
        reason=reason,
        session_id=browser.host.session_id,
        status=HandoffStatus.PENDING,
        saves_login=category is SensitiveCategory.CREDENTIALS and settings.BROWSER_PERSIST_LOGINS,
        live_view_url=(
            await create_live_view_link(browser.host.session_id, owner.user_id, handoff_id)
            if on_bot
            else None
        ),
    )
    await browser.touch()
    show_handoff(browser, card)
    try:
        outcome = await await_handoff(handoff_id, settings.BROWSER_USE_HANDOFF_TIMEOUT_SECONDS)
    except asyncio.CancelledError:
        # The executor was stopped mid-wait: the card must not go on asking.
        await asyncio.shield(cancel_handoff(handoff_id))
        show_handoff(browser, card.model_copy(update={"status": HandoffStatus.CANCELLED}))
        raise
    show_handoff(browser, card.model_copy(update={"status": outcome.status, "live_view_url": None}))
    if outcome.status is HandoffStatus.CANCELLED:
        return HANDOFF_STOPPED
    if outcome.status is not HandoffStatus.COMPLETED:
        return HANDOFF_NOT_COMPLETED.format(status=outcome.status.value)
    note = (outcome.message or "").strip()
    if outcome.redirect:
        return HANDOFF_REDIRECTED.format(note=note)
    if category is SensitiveCategory.CREDENTIALS:
        browser.host.mark_authenticated(await browser.driver.url())
    return HANDOFF_COMPLETED_WITH_NOTE.format(note=note) if note else HANDOFF_COMPLETED
