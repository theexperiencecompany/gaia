"""Login-free integration-connect links for bots / non-UI surfaces.

A bot user can't click an in-chat "Connect" card and isn't logged into a
browser. This mints a short, single-use link they can open in any browser to
start the OAuth flow for ONE integration — no GAIA login required, because the
link itself is the credential.

A one-time link (services/one_time_links.py): spent on first use, bounded lifetime
(CONNECT_LINK_TTL_SECONDS), and its endpoint only redirects into OAuth, never returns data.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.constants.one_time_links import CONNECT_LINK_TTL_SECONDS, OneTimeLinkKind
from app.db.repositories.one_time_links import one_time_link_repository
from app.db.repositories.users import user_repository
from app.schemas.integrations.responses import ConnectLinkPreviewResponse
from app.services.integrations.integration_resolver import IntegrationResolver
from app.services.one_time_links import mint_link
from app.utils.email_utils import mask_email
from shared.py.wide_events import log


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
    binding = ConnectLinkBinding(
        user_id=user_id, integration_id=integration_id, account_id=account_id
    )
    url = await mint_link(OneTimeLinkKind.CONNECT, binding, CONNECT_LINK_TTL_SECONDS)
    if url is None:
        log.warning("connect-link: could not store code (Redis unavailable) — generic prompt")
    return url


async def resolve_and_consume_connect_code(code: str) -> ConnectLinkBinding | None:
    """Atomically consume a connect code; None for an unknown, expired, or already-used one.

    The code is deleted on first read (GETDEL), enforcing single-use.
    """
    binding = await one_time_link_repository.spend(
        OneTimeLinkKind.CONNECT, code, ConnectLinkBinding
    )
    if binding is None:
        return None
    log.set(auth={"user_id": binding.user_id, "provider": binding.integration_id})
    return binding


async def preview_connect_code(code: str) -> ConnectLinkPreviewResponse | None:
    """Describe what a live code connects, without spending it; None for a dead code."""
    binding = await one_time_link_repository.peek(OneTimeLinkKind.CONNECT, code, ConnectLinkBinding)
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
        account_email=mask_email(user.email) if user.email else None,
    )
