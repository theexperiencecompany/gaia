"""Login-free integration-connect links for bots / non-UI surfaces.

A bot user can't click an in-chat "Connect" card and isn't logged into a
browser. This mints a short, single-use link they can open in any browser to
start the OAuth flow for ONE integration — no GAIA login required, because the
link itself is the credential.

Security properties: a high-entropy opaque code (96-bit, secrets.token_urlsafe)
testable only via the rate-limited connect-link endpoint (no offline oracle);
server-side binding, so nothing sensitive travels in the link; single-use via
atomic GETDEL on first open; a bounded lifetime (CONNECT_LINK_TTL_MINUTES);
opened only with the one-time token the confirmation page was given; and an
endpoint that only redirects into OAuth, never returns data.
"""

from __future__ import annotations

import secrets

from pydantic import BaseModel, ConfigDict, Field

from app.config.settings import settings
from app.constants.auth import CONNECT_LINK_CODE_BYTES, CONNECT_LINK_TTL_MINUTES
from app.constants.cache import CONNECT_LINK_CONFIRM_PREFIX, CONNECT_LINK_PREFIX
from app.db.redis import get_and_delete_cache, get_cache, set_cache
from app.db.repositories.users import user_repository
from app.models.user_models import AuthenticatedUser
from app.schemas.integrations.responses import ConnectLinkPreviewResponse
from app.services.integrations.integration_resolver import IntegrationResolver
from app.utils.email_utils import mask_email
from app.utils.errors import AppError
from shared.py.wide_events import log

CONNECT_LINK_FRONTEND_PATH = "/connect"


def _code_key(code: str) -> str:
    return f"{CONNECT_LINK_PREFIX}:{code}"


def _confirm_key(code: str, token: str) -> str:
    return f"{CONNECT_LINK_CONFIRM_PREFIX}:{code}:{token}"


class ConnectLinkBinding(BaseModel):
    """Who a connect link signs in, and to what; stored server-side under the link's code."""

    model_config = ConfigDict(frozen=True)

    user_id: str = Field(min_length=1)
    integration_id: str = Field(min_length=1)
    # The expired account to sign back in; None starts a new connection.
    account_id: str | None = None
    # integration_id names a chat app whose own account is linked, not an integration.
    chat_app: bool = False


async def build_connect_link_url(
    user_id: str, integration_id: str, account_id: str | None = None, *, chat_app: bool = False
) -> str | None:
    """Mint a single-use connect link pointing at the frontend /connect/<code>.

    Returns None when the binding can't be stored (Redis unavailable/failed) so
    callers degrade to a generic connect prompt instead of handing out a link
    that can't resolve.
    """
    code = secrets.token_urlsafe(CONNECT_LINK_CODE_BYTES)
    binding = ConnectLinkBinding(
        user_id=user_id, integration_id=integration_id, account_id=account_id, chat_app=chat_app
    )
    stored = await set_cache(
        _code_key(code), binding, ttl=CONNECT_LINK_TTL_MINUTES * 60, model=ConnectLinkBinding
    )
    if not stored:
        log.warning("connect-link: could not store code (Redis unavailable) — generic prompt")
        return None

    base = settings.FRONTEND_URL.rstrip("/")
    return f"{base}{CONNECT_LINK_FRONTEND_PATH}/{code}"


async def issue_confirmation(code: str) -> str:
    """Mint the one-time token the confirmation page posts back with code."""
    token = secrets.token_urlsafe()
    if not await set_cache(_confirm_key(code, token), True, ttl=CONNECT_LINK_TTL_MINUTES * 60):
        raise AppError(
            message="This link can't be opened right now",
            why="The confirmation token could not be stored in Redis",
            fix="Reload the page to try again",
            status_code=503,
            code="connect_link_unavailable",
        )
    return token


async def consume_confirmation(code: str, token: str) -> bool:
    """Spend a confirmation token; False when the page never got it for this code, or it was used."""
    return await get_and_delete_cache(_confirm_key(code, token)) is True


async def resolve_and_consume_connect_code(code: str) -> ConnectLinkBinding | None:
    """Atomically consume a connect code; None for an unknown, expired, or already-used one.

    The code is deleted on first read (GETDEL), enforcing single-use.
    """
    binding = await get_and_delete_cache(_code_key(code), ConnectLinkBinding)
    if binding is None:
        return None
    log.set(auth={"user_id": binding.user_id, "provider": binding.integration_id})
    return binding


async def preview_connect_code(
    code: str, visitor: AuthenticatedUser | None
) -> ConnectLinkPreviewResponse | None:
    """Describe what a live code connects and let the page confirm it; None for a dead code."""
    binding = await get_cache(_code_key(code), ConnectLinkBinding)
    if binding is None:
        return None
    user = await user_repository.get(binding.user_id)
    if user is None:
        return None
    if binding.chat_app:
        name, icon_url = binding.integration_id.capitalize(), None
    else:
        resolved = await IntegrationResolver.resolve(binding.integration_id)
        if resolved is None:
            return None
        name, icon_url = resolved.name, resolved.icon_url
    for_someone_else = visitor is not None and visitor.user_id != binding.user_id
    return ConnectLinkPreviewResponse(
        integration_id=binding.integration_id,
        integration_name=name,
        icon_url=icon_url,
        account_email=mask_email(user.email),
        signed_in_as=visitor.email if visitor and for_someone_else else None,
        confirm_token=None if for_someone_else else await issue_confirmation(code),
    )
