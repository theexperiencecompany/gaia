"""Whose phone a texted link's login came from, proved from that user's own chat.

A link is only a code, and a login goes to whoever the link belongs to: text someone your
link and their login is yours. So a login from a phone GAIA does not know waits, sealed, and
the phone shows a number. Only when the link's owner sends that number to GAIA from their own
chat is it used, and the phone known from then on. The number sent from any other account
means the link was somebody else's, and the login is thrown away.
"""

from __future__ import annotations

from enum import StrEnum
import hashlib
import re
import secrets

from pydantic import BaseModel

from app.constants.browser import (
    BROWSER_PHONE_CHECK_PREFIX,
    BROWSER_PHONE_CHECK_SECONDS,
    BROWSER_PHONE_CHECK_TRIES,
    BROWSER_PHONE_CHECK_TRIES_PREFIX,
    BROWSER_PHONE_CHECK_TRIES_SECONDS,
    BROWSER_PHONE_KNOWN_PREFIX,
    BROWSER_PHONE_KNOWN_SECONDS,
)
from app.db.redis import redis_cache
from app.schemas.browser import SiteLoginRequest
from app.services.browser.exceptions import (
    BrowserClosedLoginKept,
    BrowserUnavailableError,
    SiteLoginRefused,
)
from app.services.browser.site_login import finish_sign_in
from app.services.browser.storage_persistence import seal, unseal
from shared.py.wide_events import log

#: A whole message that says a number, with a few words around it at most.
_SAYS_A_NUMBER = re.compile(r"\D{0,40}(\d{3})[ -]?(\d{3})\D{0,10}")
_ATTEMPTS_TO_STORE = 5


class PhoneCheckOutcome(StrEnum):
    """What became of the login a number was shown for, told to GAIA beside the user's message."""

    SIGNED_IN = "[This is the number their phone showed: GAIA's browser now has their sign-in.]"
    NOT_THEIRS = (
        "[This number belongs to a sign-in link from somebody else's GAIA. The sign-in they made "
        "there was thrown away and nobody got it. Tell them, and that they should ignore that link.]"
    )
    NOT_TAKEN = "[This is the number their phone showed, but the sign-in could not be used. A new link is needed.]"


class _WaitingLogin(BaseModel):
    """A login held back until its phone is proved the user's, sealed."""

    handoff_id: str
    user_id: str
    phone: str
    login: str


def _phone_key(phone_secret: str) -> str:
    """Name a phone by its secret without keeping the secret."""
    return hashlib.sha256(phone_secret.encode()).hexdigest()


def _known_key(user_id: str, phone: str) -> str:
    return f"{BROWSER_PHONE_KNOWN_PREFIX}{user_id}:{phone}"


async def is_known_phone(user_id: str, phone_secret: str) -> bool:
    """Whether the user has proved this phone theirs, keeping it known for as long again when so."""
    key = _known_key(user_id, _phone_key(phone_secret))
    return bool(await redis_cache.client.expire(key, BROWSER_PHONE_KNOWN_SECONDS))


async def hold_login(
    handoff_id: str, user_id: str, phone_secret: str, login: SiteLoginRequest
) -> str:
    """Hold a login until its phone is proved the user's; return the number that phone is to show."""
    waiting = _WaitingLogin(
        handoff_id=handoff_id,
        user_id=user_id,
        phone=_phone_key(phone_secret),
        login=seal(login.model_dump_json(by_alias=True)),
    ).model_dump_json()
    for _ in range(_ATTEMPTS_TO_STORE):
        number = f"{secrets.randbelow(1_000_000):06d}"
        if await redis_cache.client.set(
            f"{BROWSER_PHONE_CHECK_PREFIX}{number}",
            waiting,
            ex=BROWSER_PHONE_CHECK_SECONDS,
            nx=True,
        ):
            return number
    raise BrowserUnavailableError("No number was free for the phone to show")


async def check_phone_number(user_id: str, text: str) -> PhoneCheckOutcome | None:
    """Settle the login whose number a user's message says; None when it says none that waits."""
    said = _SAYS_A_NUMBER.fullmatch(text.strip())
    if said is None or not await _may_try(user_id):
        return None
    raw = await redis_cache.client.getdel(f"{BROWSER_PHONE_CHECK_PREFIX}{said[1]}{said[2]}")
    if raw is None:
        return None
    waiting = _WaitingLogin.model_validate_json(raw)
    log.set(browser={"handoff_id": waiting.handoff_id, "operation": "phone_check"})
    if waiting.user_id != user_id:
        log.audit("threw away a login made from another user's link", actor=user_id)
        return PhoneCheckOutcome.NOT_THEIRS
    await redis_cache.client.set(
        _known_key(user_id, waiting.phone), "1", ex=BROWSER_PHONE_KNOWN_SECONDS
    )
    login = SiteLoginRequest.model_validate_json(unseal(waiting.login))
    try:
        settled = await finish_sign_in(waiting.handoff_id, user_id, login)
    except BrowserClosedLoginKept:
        # Its browser closed while they read the number: the login is saved for the next one.
        return PhoneCheckOutcome.SIGNED_IN
    except SiteLoginRefused:
        return PhoneCheckOutcome.NOT_TAKEN
    return PhoneCheckOutcome.NOT_TAKEN if settled is None else PhoneCheckOutcome.SIGNED_IN


async def with_phone_check(user_id: str, text: str) -> str:
    """Settle the login whose number a message says, and return the message with what came of it for GAIA."""
    checked = await check_phone_number(user_id, text)
    return text if checked is None else f"{text}\n{checked.value}"


async def _may_try(user_id: str) -> bool:
    """Count a number a user sent; False once they sent too many to be reading them off a phone."""
    key = f"{BROWSER_PHONE_CHECK_TRIES_PREFIX}{user_id}"
    tries = await redis_cache.client.incr(key)
    if tries == 1:
        await redis_cache.client.expire(key, BROWSER_PHONE_CHECK_TRIES_SECONDS)
    return tries <= BROWSER_PHONE_CHECK_TRIES
