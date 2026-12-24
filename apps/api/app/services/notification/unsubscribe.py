"""Signed, stateless unsubscribe tokens for notification emails.

An email's unsubscribe link must work with no login, from any mail
client, so the token itself carries and authenticates the user id (HMAC-signed
via itsdangerous) instead of relying on a session.
"""

from __future__ import annotations

from itsdangerous import BadSignature, URLSafeSerializer

from app.config.settings import settings
from app.constants.notifications import NotificationChannel
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.models.outbox_models import MarketingContactRemoval, Owed
from app.services.analytics_service import capture
from app.utils.configured import configured
from shared.py.analytics import UserId
from shared.py.analytics.catalog.notifications import NotificationUnsubscribed

_SALT = "email-unsubscribe"


def _serializer() -> URLSafeSerializer:
    return URLSafeSerializer(
        configured(settings.EMAIL_UNSUBSCRIBE_SECRET, "EMAIL_UNSUBSCRIBE_SECRET"), salt=_SALT
    )


def build_unsubscribe_url(user_id: str) -> str:
    """Build the absolute one-click unsubscribe URL for a user."""
    token = _serializer().dumps(user_id)
    return f"{settings.HOST}/api/v1/notifications/unsubscribe?token={token}"


def build_unsubscribe_headers(user_id: str) -> dict[str, str]:
    """Build RFC 8058 one-click unsubscribe headers for a lifecycle email."""
    return {
        "List-Unsubscribe": f"<{build_unsubscribe_url(user_id)}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }


def verify_unsubscribe_token(token: str) -> str | None:
    """Return the user_id a token was signed for, or None if invalid/tampered."""
    if not settings.EMAIL_UNSUBSCRIBE_SECRET:
        return None
    try:
        decoded = _serializer().loads(token)
    except BadSignature:
        return None
    return decoded if isinstance(decoded, str) else None


@unit_of_work
async def stop_all_emails(user_id: str) -> None:
    """Turn the email channel off and owe the marketing list removal: every "stop emailing me"."""
    if await user_repository.get(user_id) is None:
        return
    await user_repository.set_channel_preferences(user_id, {NotificationChannel.EMAIL.value: False})
    await outbox_repository.add(
        [Owed(payload=MarketingContactRemoval(user_id=user_id), key=user_id)], user_id=user_id
    )


def report_unsubscribed(user_id: str) -> None:
    """Capture that a user turned GAIA's email off; call once their write has landed."""
    capture(UserId(user_id), NotificationUnsubscribed())
