"""Login-free integration-connect links for bots / non-UI surfaces.

A bot user can't click an in-chat "Connect" card and isn't logged into a
browser. This mints a short, single-use link they can open in any browser to
start the OAuth flow for ONE integration — no GAIA login required, because the
link itself is the credential.

Security properties: a high-entropy opaque code (96-bit, secrets.token_urlsafe)
testable only via the rate-limited connect-link endpoint (no offline oracle);
server-side binding, so nothing sensitive travels in the link; single-use via
atomic GETDEL on first open; a bounded lifetime (CONNECT_LINK_TTL_MINUTES);
and an endpoint that only redirects into OAuth, never returns data.
"""

from __future__ import annotations

import base64
from collections.abc import Iterable
import hashlib
import secrets

from pydantic import BaseModel, ConfigDict, Field

from app.config.settings import settings
from app.constants.auth import (
    CONNECT_LINK_CODE_BYTES,
    CONNECT_LINK_TTL_MINUTES,
    CONNECT_PLACEHOLDER_TTL_DAYS,
)
from app.constants.cache import (
    CONNECT_LINK_PREFIX,
    CONNECT_PLACEHOLDER_PREFIX,
    ONE_DAY_TTL,
)
from app.db.redis import get_and_delete_cache, get_cache, set_cache
from app.db.repositories.users import user_repository
from app.schemas.integrations.responses import ConnectLinkPreviewResponse
from app.services.integrations.integration_resolver import IntegrationResolver
from app.utils.email_utils import mask_email
from shared.py.wide_events import log

CONNECT_LINK_FRONTEND_PATH = "/connect"


def _code_key(code: str) -> str:
    return f"{CONNECT_LINK_PREFIX}:{code}"


class ConnectLinkBinding(BaseModel):
    """Who a connect link signs in, and to what; stored server-side under the link's code."""

    model_config = ConfigDict(frozen=True)

    user_id: str = Field(min_length=1)
    integration_id: str = Field(min_length=1)
    # The expired account to sign back in; None starts a new connection.
    account_id: str | None = None


async def build_connect_link_url(
    user_id: str, integration_id: str, account_id: str | None = None
) -> str | None:
    """Mint a single-use connect link pointing at the frontend /connect/<code>.

    Returns None when the binding can't be stored (Redis unavailable/failed) so
    callers degrade to a generic connect prompt instead of handing out a link
    that can't resolve.
    """
    code = await _mint_code(
        ConnectLinkBinding(user_id=user_id, integration_id=integration_id, account_id=account_id)
    )
    return None if code is None else _code_url(code)


async def _mint_code(binding: ConnectLinkBinding) -> str | None:
    code = secrets.token_urlsafe(CONNECT_LINK_CODE_BYTES)
    stored = await set_cache(
        _code_key(code), binding, ttl=CONNECT_LINK_TTL_MINUTES * 60, model=ConnectLinkBinding
    )
    if not stored:
        log.warning("connect-link: could not store code (Redis unavailable) — generic prompt")
        return None
    return code


def _code_url(code: str) -> str:
    return f"{settings.FRONTEND_URL.rstrip('/')}{CONNECT_LINK_FRONTEND_PATH}/{code}"


#: 10 base32 characters of the binding's hash: short enough for a model to copy whole.
_PLACEHOLDER_ID_LENGTH = 10


class ConnectPlaceholder(BaseModel):
    """What a reply's connect placeholder opens, and the code its link shows while unspent."""

    model_config = ConfigDict(frozen=True)

    binding: ConnectLinkBinding
    code: str | None = None


def _placeholder_key(user_id: str, placeholder_id: str) -> str:
    return f"{CONNECT_PLACEHOLDER_PREFIX}:{user_id}:{placeholder_id}"


async def _keep_placeholder(user_id: str, placeholder_id: str, kept: ConnectPlaceholder) -> bool:
    return await set_cache(
        _placeholder_key(user_id, placeholder_id),
        kept,
        ttl=CONNECT_PLACEHOLDER_TTL_DAYS * ONE_DAY_TTL,
        model=ConnectPlaceholder,
    )


async def connect_placeholder_id(
    user_id: str, integration_id: str, account_id: str | None = None
) -> str | None:
    """Register the id a reply's connect placeholder carries; None when it can't be stored.

    The same binding always gets the same id, so a model never handles a URL or a code:
    resolve_connect_placeholders turns the id into a live link where the reply is delivered.
    """
    binding = ConnectLinkBinding(
        user_id=user_id, integration_id=integration_id, account_id=account_id
    )
    digest = hashlib.sha256(binding.model_dump_json().encode()).digest()
    placeholder_id = base64.b32encode(digest).decode().lower()[:_PLACEHOLDER_ID_LENGTH]
    if not await _keep_placeholder(user_id, placeholder_id, ConnectPlaceholder(binding=binding)):
        log.warning("connect-link: could not store placeholder (Redis unavailable)")
        return None
    return placeholder_id


async def resolve_connect_placeholders(
    user_id: str, placeholder_ids: Iterable[str]
) -> dict[str, str | None]:
    """Return the live connect link each of the user's placeholder ids opens; None for one that names none.

    Every render of a reply shows the same link while its code is unspent; once it is
    opened or expires, the next render mints a fresh one.
    """
    return {
        placeholder_id: await _live_link(user_id, placeholder_id)
        for placeholder_id in placeholder_ids
    }


async def _live_link(user_id: str, placeholder_id: str) -> str | None:
    kept = await get_cache(_placeholder_key(user_id, placeholder_id), ConnectPlaceholder)
    if kept is None:
        return None
    if kept.code is not None and await get_cache(_code_key(kept.code), ConnectLinkBinding):
        return _code_url(kept.code)
    code = await _mint_code(kept.binding)
    if code is None:
        return None
    await _keep_placeholder(user_id, placeholder_id, kept.model_copy(update={"code": code}))
    return _code_url(code)


async def resolve_and_consume_connect_code(code: str) -> ConnectLinkBinding | None:
    """Atomically consume a connect code; None for an unknown, expired, or already-used one.

    The code is deleted on first read (GETDEL), enforcing single-use.
    """
    binding = await get_and_delete_cache(_code_key(code), ConnectLinkBinding)
    if binding is None:
        return None
    log.set(auth={"user_id": binding.user_id, "provider": binding.integration_id})
    return binding


async def preview_connect_code(code: str) -> ConnectLinkPreviewResponse | None:
    """Describe what a live code connects, without spending it; None for a dead code."""
    binding = await get_cache(_code_key(code), ConnectLinkBinding)
    if binding is None:
        return None
    resolved = await IntegrationResolver.resolve(binding.integration_id)
    user = await user_repository.get(binding.user_id)
    if resolved is None or user is None:
        return None
    return ConnectLinkPreviewResponse(
        integration_id=binding.integration_id,
        integration_name=resolved.name,
        icon_url=resolved.icon_url,
        account_email=mask_email(user.email),
    )
