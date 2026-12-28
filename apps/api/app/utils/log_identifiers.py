"""Hashed identifiers and input-free text for wide-event fields that would otherwise carry PII."""

from pydantic import ValidationError

from app.config.settings import settings
from shared.py.logging import hash_log_identifier, text_shape
from shared.py.wide_events import TextShape


def _log_hash_secret() -> str | None:
    return settings.BOT_LOG_HASH_SECRET or settings.GAIA_BOT_API_KEY


def hash_platform_user_id(platform_user_id: str) -> str:
    """Hash a bot platform's user id with the bots' key, so user_hash joins their lines."""
    hashed: str = hash_log_identifier(platform_user_id, _log_hash_secret())
    return hashed


def hash_short_link_slug(slug: str) -> str:
    """Hash a heygaia.link slug for a log field.

    The slug is the capability, so a plaintext one in a log line is a working
    link to someone's artifact.
    """
    hashed: str = hash_log_identifier(slug, _log_hash_secret())
    return hashed


def hash_link_viewer(ip: str, user_agent: str) -> str:
    """Hash a signed-out link viewer's address and browser into one stable, unreadable key."""
    hashed: str = hash_log_identifier(f"{ip}|{user_agent}", _log_hash_secret())
    return hashed


def user_text_shape(text: str) -> TextShape:
    """Shape of a user's query or message for a log field, keyed like every other log hash."""
    return text_shape(text, _log_hash_secret())


def loggable_error(exc: Exception) -> str:
    """Return an exception's message; a validation error's names its fields, never the input it quotes."""
    if isinstance(exc, ValidationError):
        return exc.json(include_input=False, include_url=False)
    return str(exc)
