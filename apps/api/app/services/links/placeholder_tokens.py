"""The stand-in a model writes for a heygaia.link, minted and read from its target alone so the conversation core can name one without a database."""

import base64
import binascii
import hashlib
import re

from pydantic import TypeAdapter, ValidationError

from app.models.short_link_models import LinkTarget

PLACEHOLDER_PREFIX = "gaia-link:"
#: 10 base32 characters (50 bits) of the target's hash: unique per owner, short enough to copy whole.
SHORT_ID_LENGTH = 10
PLACEHOLDER_CHARS = "A-Za-z0-9_-"
PLACEHOLDER = re.compile(rf"{PLACEHOLDER_PREFIX}([{PLACEHOLDER_CHARS}]+)")
_SHORT_ID = re.compile(rf"[a-z2-7]{{{SHORT_ID_LENGTH}}}")
_TARGET: TypeAdapter[LinkTarget] = TypeAdapter(LinkTarget)


def short_id(target: LinkTarget) -> str:
    """Return the target's short id: the same for a target every time."""
    digest = hashlib.sha256(_TARGET.dump_json(target)).digest()
    return base64.b32encode(digest).decode().lower()[:SHORT_ID_LENGTH]


def link_placeholder(target: LinkTarget) -> str:
    """Return the stand-in for the target's link that a model may carry and repeat: the same for a target every time."""
    return PLACEHOLDER_PREFIX + short_id(target)


def _legacy_short_id(token: str) -> str | None:
    """Return the short id of a base64 target token minted before short ids; None when it names no target."""
    try:
        # The decoder drops padding past what the token needs, so the most it can need will do.
        return short_id(_TARGET.validate_json(base64.urlsafe_b64decode(token + "==")))
    except (binascii.Error, ValidationError):
        return None


def token_short_id(token: str) -> str | None:
    """Return the short id a placeholder's token names, whether current or legacy; None when it names no target."""
    return token if _SHORT_ID.fullmatch(token) else _legacy_short_id(token)


def is_current_token(token: str) -> bool:
    """Say whether the token is a short id rather than a legacy base64 target."""
    return _SHORT_ID.fullmatch(token) is not None
