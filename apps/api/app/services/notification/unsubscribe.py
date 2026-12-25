"""Signed, stateless unsubscribe links for the email a person can turn off.

A link must work with no login, from any mail client, so its token carries the person and the
topic it stops (HMAC-signed via itsdangerous) instead of relying on a session.
"""

from __future__ import annotations

from dataclasses import dataclass

from itsdangerous import BadSignature, URLSafeSerializer
from pydantic import TypeAdapter, ValidationError

from app.config.settings import settings
from app.constants.email import EmailTopic
from app.utils.configured import configured

_SALT = "email-unsubscribe"
#: What a token signs. A bare id is a link from before topics, still sitting in people's inboxes.
_SIGNED: TypeAdapter[tuple[str, EmailTopic] | str] = TypeAdapter(tuple[str, EmailTopic] | str)


@dataclass(frozen=True, slots=True)
class Unsubscribe:
    """Who a link is for, and the topic it stops; None stops all email."""

    user_id: str
    topic: EmailTopic | None


def _serializer() -> URLSafeSerializer:
    return URLSafeSerializer(
        configured(settings.EMAIL_UNSUBSCRIBE_SECRET, "EMAIL_UNSUBSCRIBE_SECRET"), salt=_SALT
    )


def build_unsubscribe_url(user_id: str, topic: EmailTopic) -> str:
    """Build the absolute URL that stops one topic of a user's email."""
    token = _serializer().dumps([user_id, topic.value])
    return f"{settings.HOST}/api/v1/notifications/unsubscribe?token={token}"


def build_unsubscribe_headers(url: str) -> dict[str, str]:
    """Build the RFC 8058 headers that give mail apps their one-click unsubscribe button."""
    return {
        "List-Unsubscribe": f"<{url}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }


def read_unsubscribe_token(token: str) -> Unsubscribe | None:
    """Return what a token was signed to stop, or None if it is invalid or tampered with."""
    if not settings.EMAIL_UNSUBSCRIBE_SECRET:
        return None
    try:
        signed = _SIGNED.validate_python(_serializer().loads(token))
    except (BadSignature, ValidationError):
        return None
    if isinstance(signed, str):
        return Unsubscribe(user_id=signed, topic=None)
    return Unsubscribe(*signed)
