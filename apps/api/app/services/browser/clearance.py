"""The proof a user passed a site's bot check, kept so a later browser of theirs is not asked again.

Kept apart from saved logins, for every site a run visits: it signs nobody in and carries
no preference. One encrypted jar per user in Redis; losing it costs a check, nothing else.
"""

from __future__ import annotations

import time

from cryptography.fernet import InvalidToken
from playwright.sync_api import StorageState, StorageStateCookie

from app.config.settings import settings
from app.constants.browser import (
    BROWSER_CLEARANCE_COOKIES,
    BROWSER_CLEARANCE_KEY_PREFIX,
    BROWSER_CLEARANCE_TTL_SECONDS,
)
from app.constants.log_tags import LogTag
from app.db.redis import redis_cache
from app.services.browser.storage_persistence import decrypt_state, encrypt_state
from app.utils.sites import on_site
from shared.py.wide_events import log

_CookieKey = tuple[str | None, str | None, str | None]


def _key(user_id: str) -> str:
    return f"{BROWSER_CLEARANCE_KEY_PREFIX}{user_id}"


def _identity(cookie: StorageStateCookie) -> _CookieKey:
    return cookie.get("name"), cookie.get("domain"), cookie.get("path")


def _host(cookie: StorageStateCookie) -> str:
    return (cookie.get("domain") or "").removeprefix(".")


def _is_clearance(cookie: StorageStateCookie) -> bool:
    return cookie.get("name") in BROWSER_CLEARANCE_COOKIES


def _expires(cookie: StorageStateCookie) -> float:
    return cookie.get("expires") or 0


def _unexpired(state: StorageState) -> list[StorageStateCookie]:
    now = time.time()
    return [cookie for cookie in state.get("cookies", []) if _expires(cookie) > now]


def _enabled() -> bool:
    return settings.BROWSER_PERSIST_LOGINS and bool(settings.BROWSER_STATE_ENCRYPTION_KEY)


async def _load(user_id: str) -> list[StorageStateCookie]:
    """Return the user's unexpired clearance cookies; none when there are none, or none a changed key can read."""
    blob = await redis_cache.get(_key(user_id)) if _enabled() else None
    if not isinstance(blob, str):
        return []
    try:
        return _unexpired(decrypt_state(blob))
    except InvalidToken:
        return []


async def _store(user_id: str, cookies: list[StorageStateCookie]) -> None:
    blob = encrypt_state(StorageState(cookies=cookies, origins=[]))
    await redis_cache.set(_key(user_id), blob, ttl=BROWSER_CLEARANCE_TTL_SECONDS)


async def with_clearance(user_id: str, saved_login: StorageState | None) -> StorageState | None:
    """Return saved_login plus the user's clearance cookies for every site; what the login holds wins."""
    jar = await _load(user_id)
    if not jar:
        return saved_login
    login: StorageState = saved_login or StorageState(cookies=[], origins=[])
    held = {_identity(cookie) for cookie in login.get("cookies", [])}
    return StorageState(
        cookies=login.get("cookies", []) + [c for c in jar if _identity(c) not in held],
        origins=login.get("origins", []),
    )


async def remember_clearance(user_id: str, state: StorageState) -> None:
    """Keep the clearance cookies in a finished browser's state, beside those of the user's other sites."""
    if not _enabled():
        return
    fresh = {_identity(cookie): cookie for cookie in _unexpired(state) if _is_clearance(cookie)}
    if not fresh:
        return
    kept = {_identity(cookie): cookie for cookie in await _load(user_id)}
    await _store(user_id, list((kept | fresh).values()))
    log.info(f"{LogTag.BROWSER} Kept passed bot checks", cookie_count=len(fresh))


async def forget_clearance(user_id: str, domain: str | None = None) -> None:
    """Drop the user's clearance for domain and its subdomains, or for every site."""
    left = [c for c in await _load(user_id) if domain is not None and not on_site(_host(c), domain)]
    if left:
        await _store(user_id, left)
    else:
        await redis_cache.delete(_key(user_id))
