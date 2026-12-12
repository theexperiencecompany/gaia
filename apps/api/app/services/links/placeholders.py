"""The stand-in a model writes for a heygaia.link, swapped for the real URL only on its way to the user.

A link's URL is a capability once its owner widens it, so it never enters a
tool result, a checkpoint or a trace: the model is handed link_placeholder(...),
a short id derived from the target, and copies it into its reply;
resolve_link_placeholders replaces it with the target's live link where the reply
is delivered. A token naming no live link by then (sharing stopped, or a model
miscopied it) reads as unavailable, never as nothing.
"""

import re

from app.db.repositories.short_links import short_link_repository
from app.services.links.placeholder_tokens import (
    PLACEHOLDER,
    PLACEHOLDER_CHARS,
    PLACEHOLDER_PREFIX,
    is_current_token,
    short_id,
    token_short_id,
)
from app.services.links.urls import build_url
from shared.py.wide_events import log

#: What a reader sees where a placeholder names no live link.
UNAVAILABLE_LINK = "(link unavailable)"
#: How a tool result tells the model to use a placeholder.
LINK_NOTE = (
    "To give the user a link, write its gaia-link: placeholder exactly as given (on its own or as "
    "a markdown link target); it becomes their link when your reply is delivered. It opens for "
    "the user alone until they share it wider from the link's menu."
)
_TRAILING_PLACEHOLDER = re.compile(rf"{PLACEHOLDER_PREFIX}[{PLACEHOLDER_CHARS}]+\Z")
# A markdown link around a placeholder: an unresolvable one keeps its label as plain text.
_MARKDOWN_LINK = re.compile(rf"\[([^\]\n]*)\]\({PLACEHOLDER_PREFIX}([{PLACEHOLDER_CHARS}]+)\)")


def _warn_unavailable(user_id: str, token: str, found: str | None) -> None:
    """Warn that a placeholder named no live link, by its shape alone: its content names the user's file."""
    log.warning(
        "link placeholder named no live link",
        user_id=user_id,
        token_format="short_id" if is_current_token(token) else "legacy_base64",
        token_length=len(token),
        reason="no_live_link" if found is not None else "names_no_target",
    )


async def resolve_link_placeholders(user_id: str | None, text: str) -> str:
    """Replace each placeholder in text with the live link it stands for, read under user_id.

    A placeholder with no live link reads as UNAVAILABLE_LINK, after its label when written
    as a markdown link, and is warned about. Without a user text is returned as is.
    """
    tokens = set(PLACEHOLDER.findall(text))
    if user_id is None or not tokens:
        return text
    live = {
        short_id(link.target): build_url(link.slug)
        for link in await short_link_repository.live_for_owner(user_id)
    }
    urls: dict[str, str | None] = {}
    for token in sorted(tokens):
        found = token_short_id(token)
        urls[token] = live.get(found) if found is not None else None
        if urls[token] is None:
            _warn_unavailable(user_id, token, found)
    text = _MARKDOWN_LINK.sub(
        lambda match: f"[{match[1]}]({url})"
        if (url := urls[match[2]])
        else f"{match[1]} {UNAVAILABLE_LINK}",
        text,
    )
    return PLACEHOLDER.sub(lambda match: urls[match[1]] or UNAVAILABLE_LINK, text)


# The end of a reply mid-markdown-link: its label, or a target that may still become a placeholder.
_OPEN_LINK_TAIL = re.compile(r"\[[^\]\n]*(?:\](?:\((?P<target>[^)\s]*))?)?\Z")


def _may_become_placeholder(target: str) -> bool:
    return PLACEHOLDER_PREFIX.startswith(target) or PLACEHOLDER.fullmatch(target) is not None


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
