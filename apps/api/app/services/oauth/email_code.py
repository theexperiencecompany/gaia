"""Sign-in with a six-digit code WorkOS emails, for a client that shows its own form.

WorkOS makes, mails, expires and checks the code, and creates its user for a new
address. GAIA counts what one address is sent and guesses.
"""

from hashlib import sha256
from typing import NamedTuple

from workos.exceptions import BadRequestException
from workos.session import Session

from app.config.settings import settings
from app.config.workos import get_async_workos_client
from app.constants.auth import (
    EMAIL_CODE_MAX_ATTEMPTS,
    EMAIL_CODE_MAX_SENDS,
    EMAIL_CODE_SEND_WINDOW_SECONDS,
    EMAIL_CODE_TTL_SECONDS,
)
from app.constants.cache import EMAIL_CODE_ATTEMPTS_PREFIX, EMAIL_CODE_SENDS_PREFIX
from app.constants.error_codes import EMAIL_CODE_INVALID, EMAIL_CODE_LIMIT
from app.db.redis import redis_cache
from app.services.oauth.oauth_service import store_user_info
from app.utils.configured import configured
from app.utils.errors import create_error


class EmailCodeSignIn(NamedTuple):
    """A finished email-code sign-in."""

    token: str
    user_id: str
    is_new_user: bool


def _key(prefix: str, email: str) -> str:
    return f"{prefix}:{sha256(email.encode()).hexdigest()}"


async def _count(key: str, window_seconds: int) -> int:
    """Count one more of something, in a window that opens with the first."""
    await redis_cache.client.set(key, "0", ex=window_seconds, nx=True)
    return await redis_cache.client.incr(key)


async def send_code(email: str) -> None:
    """Have WorkOS email a fresh code, which also gives the address its guesses back."""
    sent = await _count(_key(EMAIL_CODE_SENDS_PREFIX, email), EMAIL_CODE_SEND_WINDOW_SECONDS)
    if sent > EMAIL_CODE_MAX_SENDS:
        raise create_error(
            "Too many codes sent to this email. Try again in an hour, or use Google.",
            status_code=429,
            code=EMAIL_CODE_LIMIT,
        )
    await get_async_workos_client().user_management.create_magic_auth(email=email)
    await redis_cache.client.delete(_key(EMAIL_CODE_ATTEMPTS_PREFIX, email))


async def sign_in(email: str, code: str) -> EmailCodeSignIn:
    """Exchange a code for a sealed session, creating the GAIA account of a new address."""
    refused = create_error(
        "That code did not work. Check it, or ask for a new one.",
        status_code=400,
        code=EMAIL_CODE_INVALID,
    )
    # Counted before the check: guesses sent at once must each cost one.
    attempts = await _count(_key(EMAIL_CODE_ATTEMPTS_PREFIX, email), EMAIL_CODE_TTL_SECONDS)
    if attempts > EMAIL_CODE_MAX_ATTEMPTS:
        raise refused
    try:
        auth = await get_async_workos_client().user_management.authenticate_with_magic_auth(
            code=code, email=email
        )
    except BadRequestException as exc:
        # WorkOS puts the address in some of these messages; its code does not hold any.
        refused.meta["workos_code"] = exc.code
        raise refused from None

    user = auth.user
    name = f"{user.first_name or ''} {user.last_name or ''}".strip()
    user_id, is_new_user = await store_user_info(
        name, user.email, user.profile_picture_url, auth_method=auth.authentication_method
    )
    # The SDK seals only authorization-code sign-ins; this is the seal it makes for those.
    token = Session.seal_data(
        auth.model_dump(mode="json"),
        configured(settings.WORKOS_COOKIE_PASSWORD, "WORKOS_COOKIE_PASSWORD"),
    )
    return EmailCodeSignIn(token=token, user_id=user_id, is_new_user=is_new_user)
