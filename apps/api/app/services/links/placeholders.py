"""The stand-in a model writes for a heygaia.link, swapped for the real URL only on its way to the user.

A link's URL is a capability once its owner widens it, so it never enters a
tool result, a checkpoint or a trace: the model is handed link_placeholder(...),
a short id derived from the target, and copies it into its reply;
resolve_link_placeholders replaces it with the target's live link where the reply
is delivered. A connect placeholder (connect_placeholder) stands for a login-free
integration connect link the same way. A token naming no live link by then
(sharing stopped, or a model miscopied it) reads as unavailable, never as nothing.
"""

import base64
import binascii
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
import re

from pydantic import ValidationError

from app.db.repositories.short_links import short_link_repository
from app.models.short_link_models import (
    LINK_TARGET_ADAPTER,
    SHORT_ID_LENGTH,
    LinkTarget,
    target_short_id,
)
from app.services.connect_link_service import resolve_connect_placeholders
from app.services.links.access import dead_state
from app.services.links.urls import build_url
from shared.py.wide_events import log

PLACEHOLDER_PREFIX = "gaia-link:"
#: What sets a connect placeholder's token apart from a short link's.
_CONNECT_TOKEN_PREFIX = "connect-"
#: What a reader sees where a placeholder names no live link.
UNAVAILABLE_LINK = "(link unavailable)"
_SHORT_ID = re.compile(rf"[a-z2-7]{{{SHORT_ID_LENGTH}}}")
#: How a tool result tells the model to use any placeholder.
PLACEHOLDER_NOTE = (
    "To give the user a link, write its gaia-link: placeholder exactly as given (on its own or as "
    "a markdown link target); it becomes their link when your reply is delivered."
)
#: How a tool result tells the model to use a short-link placeholder, which can be shared wider.
LINK_NOTE = (
    f"{PLACEHOLDER_NOTE} It opens for the user alone until they share it wider from the link's "
    "menu."
)
_PLACEHOLDER_CHARS = "A-Za-z0-9_-"
_PLACEHOLDER = re.compile(rf"{PLACEHOLDER_PREFIX}([{_PLACEHOLDER_CHARS}]+)")
_TRAILING_PLACEHOLDER = re.compile(rf"{PLACEHOLDER_PREFIX}[{_PLACEHOLDER_CHARS}]+\Z")
# A markdown link around a placeholder: an unresolvable one keeps its label as plain text.
_MARKDOWN_LINK = re.compile(rf"\[([^\]\n]*)\]\({PLACEHOLDER_PREFIX}([{_PLACEHOLDER_CHARS}]+)\)")


def link_placeholder(target: LinkTarget) -> str:
    """Return the stand-in for the target's link that a model may carry and repeat: the same for a target every time."""
    return PLACEHOLDER_PREFIX + target_short_id(target)


def connect_placeholder(placeholder_id: str) -> str:
    """Return the stand-in for a connect link, by the id connect_placeholder_id registered."""
    return f"{PLACEHOLDER_PREFIX}{_CONNECT_TOKEN_PREFIX}{placeholder_id}"


def _legacy_short_id(token: str) -> str | None:
    """Return the short id of a base64 target token minted before short ids; None when it names no target."""
    try:
        # The decoder drops padding past what the token needs, so the most it can need will do.
        return target_short_id(
            LINK_TARGET_ADAPTER.validate_json(base64.urlsafe_b64decode(token + "=="))
        )
    except (binascii.Error, ValidationError):
        return None


def _token_short_id(token: str) -> str | None:
    return token if _SHORT_ID.fullmatch(token) else _legacy_short_id(token)


def _warn_unavailable(user_id: str, token: str, short_id: str | None) -> None:
    """Warn that a placeholder named no live link, by its shape alone: its content names the user's file."""
    log.warning(
        "link placeholder named no live link",
        user_id=user_id,
        token_format="short_id" if _SHORT_ID.fullmatch(token) else "legacy_base64",
        token_length=len(token),
        reason="no_live_link" if short_id is not None else "names_no_target",
    )


async def resolve_link_placeholders_many(user_id: str | None, texts: Sequence[str]) -> list[str]:
    """Replace each placeholder in texts with the live link it stands for, reading the owner's links once.

    A placeholder with no live link reads as UNAVAILABLE_LINK, after its label when written
    as a markdown link, and is warned about. Without a user, or a placeholder, texts come back as is.
    """
    tokens = {token for text in texts for token in _PLACEHOLDER.findall(text)}
    if user_id is None or not tokens:
        return list(texts)
    connect_tokens = {token for token in tokens if token.startswith(_CONNECT_TOKEN_PREFIX)}
    urls = await _short_link_urls(user_id, tokens - connect_tokens)
    connect_urls = await resolve_connect_placeholders(
        user_id, [token.removeprefix(_CONNECT_TOKEN_PREFIX) for token in connect_tokens]
    )
    for token in sorted(connect_tokens):
        urls[token] = connect_urls[token.removeprefix(_CONNECT_TOKEN_PREFIX)]
        if urls[token] is None:
            log.warning("connect placeholder named no live link", user_id=user_id)
    return [_with_urls(text, urls) for text in texts]


async def _short_link_urls(user_id: str, tokens: set[str]) -> dict[str, str | None]:
    """Return each short-link token's live URL, None (and a warning) where it names none."""
    if not tokens:
        return {}
    short_ids = {token: _token_short_id(token) for token in tokens}
    now = datetime.now(UTC)
    live = {
        target_short_id(target): build_url(link.slug)
        for link in await short_link_repository.live_by_short_ids(
            user_id, [short_id for short_id in short_ids.values() if short_id is not None]
        )
        if (target := link.live_target) is not None and dead_state(link, now) is None
    }
    urls: dict[str, str | None] = {}
    for token in sorted(tokens):
        short_id = short_ids[token]
        urls[token] = live.get(short_id) if short_id is not None else None
        if urls[token] is None:
            _warn_unavailable(user_id, token, short_id)
    return urls


def _with_urls(text: str, urls: Mapping[str, str | None]) -> str:
    text = _MARKDOWN_LINK.sub(
        lambda match: f"[{match[1]}]({url})"
        if (url := urls[match[2]])
        else f"{match[1]} {UNAVAILABLE_LINK}",
        text,
    )
    return _PLACEHOLDER.sub(lambda match: urls[match[1]] or UNAVAILABLE_LINK, text)


async def resolve_link_placeholders(user_id: str | None, text: str) -> str:
    """Replace each placeholder in text with the live link it stands for, read under user_id."""
    [resolved] = await resolve_link_placeholders_many(user_id, [text])
    return resolved


# The end of a reply mid-markdown-link: its label, or a target that may still become a placeholder.
_OPEN_LINK_TAIL = re.compile(r"\[[^\]\n]*(?:\](?:\((?P<target>[^)\s]*))?)?\Z")


def _may_become_placeholder(target: str) -> bool:
    return PLACEHOLDER_PREFIX.startswith(target) or _PLACEHOLDER.fullmatch(target) is not None


def _placeholder_tail(text: str) -> int | None:
    trailing = _TRAILING_PLACEHOLDER.search(text)
    if trailing is not None:
        return trailing.start()
    for length in range(min(len(PLACEHOLDER_PREFIX), len(text)), 0, -1):
        if PLACEHOLDER_PREFIX.startswith(text[-length:]):
            return len(text) - length
    return None


def releasable_end(text: str) -> int:
    """Return how much of a reply still streaming can go out without splitting a placeholder.

    Held back: a trailing placeholder (its token may still grow) or the start
    of one, and a trailing markdown link that may still wrap one, so a link
    that cannot resolve is never sent half-built.
    """
    open_link = _OPEN_LINK_TAIL.search(text)
    if open_link is not None and (
        open_link.group("target") is None or _may_become_placeholder(open_link.group("target"))
    ):
        return open_link.start()
    held = _placeholder_tail(text)
    return len(text) if held is None else held
