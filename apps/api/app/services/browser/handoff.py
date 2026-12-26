"""Hand one step of the live browser to the user, and settle it when they answer.

browser_handoff only shows the card and records the handoff on the browser's
record: the executor's run then ends with an ask, and the browser waits on the
user as long as an ask may (store.py). Their Done on the card settles it here,
a reply in chat when the run it starts reaches the browser (live.py); either
way a normal executor run carries on on the same browser (live.settle_handoff).
A Stop on the card is a Stop of the conversation, which releases it. A sign-in
the user finishes is saved for that site as the handoff settles. On a chat app,
GAIA writes a step to take over from the card's facts (handoff_notify.py), with its
live link: in the DM it was asked in, or, for a background run's chat that no bot
follows, the chat app its results go to. A question in a DM has no message of its own.
"""

from __future__ import annotations

import uuid

from app.browser_host.wire import BrowserHolder
from app.config.settings import settings
from app.constants.browser import (
    HANDOFF_ASKED,
    HandoffKind,
    HandoffMode,
    HandoffStatus,
    SensitiveCategory,
)
from app.constants.notifications import NotificationChannel
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.models.chat_models import SourceCategory
from app.models.notification.notification_models import ChannelConfig
from app.schemas.browser import BrowserHandoffSnapshot
from app.services.browser import host_client
from app.services.browser.cards import show_handoff
from app.services.browser.handoff_notify import AskedIn, tell_handoff_pending
from app.services.browser.live import BrowserOwner, LiveBrowser
from app.services.browser.live_view import create_live_view_link
from app.services.browser.site_login import sign_in_page, sign_in_sites
from app.services.browser.store import PendingHandoff, UserStep
from app.services.conversation.bot_followers import followed_session
from app.services.delivery.chat_channel import ChatChannel, Phone
from app.services.delivery.unwatched import unwatched_place

_CATEGORY: dict[HandoffKind, SensitiveCategory] = {
    HandoffKind.SIGN_IN: SensitiveCategory.CREDENTIALS,
    HandoffKind.VERIFICATION: SensitiveCategory.NONE,
    HandoffKind.PAYMENT: SensitiveCategory.PAYMENT,
    HandoffKind.CAPTCHA: SensitiveCategory.NONE,
}


async def hand_over(browser: LiveBrowser, reason: str, kind: HandoffKind, mode: HandoffMode) -> str:
    """Show the user the handoff card for reason, record it as waiting on them, and tell the executor to end with an ask."""
    owner = browser.owner
    category = _CATEGORY[kind] if mode is HandoffMode.TAKE_OVER else SensitiveCategory.NONE
    session_id = browser.host.session_id
    handoff_id = uuid.uuid4().hex
    url = await browser.url()
    if category is SensitiveCategory.CREDENTIALS:
        # Asked to sign in here, so no login is held for this site yet.
        browser.host.forget_login(url)
    asked = await _asked_in(
        owner, await unwatched_place(owner.user_id, owner.conversation_id), mode
    )
    if mode is HandoffMode.TAKE_OVER:
        # First: a host that refuses it leaves no step waiting on a user who was never asked.
        await host_client.give_browser(browser.host, BrowserHolder.USER)
    browser.record.handoff = PendingHandoff(
        handoff_id=handoff_id,
        category=category,
        mode=mode,
        url=url,
        asked_by=owner.stream_id,
        told=(
            mode is HandoffMode.TAKE_OVER
            and asked is not None
            and asked[0] is not AskedIn.UNWATCHED
        ),
    )
    if mode is HandoffMode.TAKE_OVER:
        browser.record.user_step = UserStep(url=url, met_by=owner.stream_id)
    await browser.touch()
    is_sign_in = category is SensitiveCategory.CREDENTIALS
    saves_login = is_sign_in and settings.BROWSER_PERSIST_LOGINS
    card = BrowserHandoffSnapshot(
        handoff_id=handoff_id,
        category=category,
        mode=mode,
        reason=browser.secrets.redact(reason),
        session_id=session_id,
        status=HandoffStatus.PENDING,
        saves_login=saves_login,
        sign_in_url=sign_in_page(url, browser.record.start_url) if is_sign_in else None,
        sign_in_sites=sorted(sign_in_sites(url, browser.record.start_url)) if is_sign_in else [],
        live_view_url=(
            await create_live_view_link(
                session_id,
                owner.user_id,
                handoff_id,
                owner.conversation_id,
                owner.source if asked[0] is not AskedIn.UNWATCHED else None,
            )
            # Only the web chat has the live view on its card: a chat app's user takes over through a link.
            if asked is not None and mode is HandoffMode.TAKE_OVER
            else None
        ),
    )
    await show_handoff(browser, card)
    if asked is not None:
        # After the card: the card is the hand-off of record, the chat app only a copy of it.
        asked_in, channels = asked
        await tell_handoff_pending(owner.user_id, owner.conversation_id, card, asked_in, channels)
    return HANDOFF_ASKED


async def _waits_on_approval(owner: BrowserOwner) -> bool:
    """Return whether the run already waits on an approval: ask_user then refuses, so its reply asks nothing."""
    return (
        owner.stream_id is not None
        and await approval_ledger_repository.find_waiting_from_run(
            owner.conversation_id, owner.stream_id
        )
        is not None
    )


async def _asked_in(
    owner: BrowserOwner, reach: ChatChannel | Phone | None, mode: HandoffMode
) -> tuple[AskedIn, tuple[ChannelConfig, ...]] | None:
    """Return the chat app chat the ask is shown in and where it is sent; None when the chat shows it already.

    The web chat's card is the ask, and a question in a followed DM is asked by the reply its run
    ends on, when that can ask one. A background run's ask is queued for the ask batch (no
    channels of its own); any other followed chat's goes to that chat app.
    """
    if reach is not None:
        # Queued for the ask batch, which sends it with the run's other asks on its own channels.
        return AskedIn.UNWATCHED, ()
    if owner.source is None or SourceCategory.from_source(owner.source) is not SourceCategory.BOT:
        return None
    session = await followed_session(owner.conversation_id)
    # No session follows it: unwatched_place reached the user instead, or nothing can.
    if session is None:
        return None
    if mode is HandoffMode.REPLY and not session.in_group and not await _waits_on_approval(owner):
        return None
    channels = (ChannelConfig(channel_type=NotificationChannel(owner.source.value)),)
    return (AskedIn.GROUP if session.in_group else AskedIn.DM), channels
