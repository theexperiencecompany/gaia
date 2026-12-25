"""Whether an integration can be connected outside its card, and the provider URL when it can."""

from typing import Literal, NamedTuple

from app.constants.connectors import MANAGED_BY_CONNECTOR
from app.constants.integrations import MANAGED_BY_MCP
from app.helpers.mcp_helpers import get_mcp_oauth_redirect_uri
from app.models.connector_models import ConnectorSpec
from app.services.connectors.connect_offer import connector_card_offer
from app.services.integrations.integration_resolver import IntegrationResolver
from app.services.mcp.mcp_client import get_mcp_client
from app.services.mcp.mcp_oauth import build_oauth_auth_url
from shared.py.wide_events import log


class StandaloneAuth(NamedTuple):
    """Whether an MCP integration can hand the model a provider OAuth URL, and what it is."""

    kind: Literal["oauth", "token_only", "unavailable", "connector", "not_mcp"]
    url: str | None = None
    card_offer: str | None = None
    connector: ConnectorSpec | None = None


async def standalone_mcp_auth(
    user_id: str, integration_id: str, *, build_url: bool
) -> StandaloneAuth:
    """Build the provider authorization URL for an OAuth MCP integration, or say why not.

    Only MCP has one. A bearer server has no OAuth endpoint, so callers must never
    offer it a login link. build_url=False classifies without paying for OAuth
    discovery or minting a state nobody will spend (a background run, a chat app).
    """
    try:
        resolved = await IntegrationResolver.resolve(integration_id)
        if (
            resolved is not None
            and resolved.managed_by == MANAGED_BY_CONNECTOR
            and resolved.connector_config is not None
        ):
            return StandaloneAuth(
                kind="connector",
                card_offer=connector_card_offer(resolved.connector_config),
                connector=resolved.connector_config,
            )
        if resolved is None or resolved.managed_by != MANAGED_BY_MCP or resolved.mcp_config is None:
            return StandaloneAuth(kind="not_mcp")
        if resolved.auth_type == "bearer":
            return StandaloneAuth(kind="token_only")
        if not resolved.requires_auth:
            return StandaloneAuth(kind="not_mcp")
        if not build_url:
            return StandaloneAuth(kind="oauth")

        mcp_client = await get_mcp_client(user_id=user_id)
        auth_url = await build_oauth_auth_url(
            mcp_client.token_store,
            integration_id=integration_id,
            redirect_uri=get_mcp_oauth_redirect_uri(),
            redirect_path="/integrations",
        )
        return StandaloneAuth(kind="oauth", url=auth_url)
    except Exception as e:
        log.warning(
            "MCP standalone authorization URL unavailable",
            integration_id=integration_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        return StandaloneAuth(kind="unavailable")
