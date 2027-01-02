"""A chat's browsers by name: the key each one is stored, held and driven under.

The main browser's key is the conversation's id. A named one's adds a digest of its
name, so a name in any language or length is a safe Redis key and process argument.
"""

from __future__ import annotations

from hashlib import sha256

from app.constants.browser import MAIN_BROWSER_NAME

#: Between a conversation's id and its named browser's digest; no conversation id holds one.
_SEPARATOR = "#"
_DIGEST_CHARS = 12


def browser_key(conversation_id: str, name: str | None) -> str:
    """Return the key of a conversation's browser: the main one's without a name; case and spacing never tell two apart."""
    wanted = " ".join((name or "").split()).casefold()
    if not wanted:
        return conversation_id
    return f"{conversation_id}{_SEPARATOR}{sha256(wanted.encode()).hexdigest()[:_DIGEST_CHARS]}"


def conversation_of(key: str) -> str:
    """Return the conversation a browser's key belongs to."""
    return key.partition(_SEPARATOR)[0]


def named(name: str | None) -> str:
    """Say a browser's name to the model, quoted as its tools take it."""
    return f'"{name}"' if name else MAIN_BROWSER_NAME
