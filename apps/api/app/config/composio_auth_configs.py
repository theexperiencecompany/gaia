"""Check the Composio project ids an instance overrides against the integration catalog.

Auth config ids and hosted MCP server ids belong to one Composio project, and the
catalog declares production's; a non-production instance supplies its own per
integration, from COMPOSIO_AUTH_CONFIG_OVERRIDES (or the admin's stored set) and
COMPOSIO_MCP_SERVER_OVERRIDES. Which auth config wins is
app.services.composio.auth_config_resolver's call; this refuses entries that
could never connect, and builds a hosted MCP server's config from its id.
"""

from collections.abc import Mapping, Sequence, Set as AbstractSet

from app.config.settings import settings
from app.constants.mcp import COMPOSIO_MCP_HOST, COMPOSIO_MCP_SERVER_IDS
from app.models.mcp_config import MCPConfig
from app.models.oauth_models import OAuthIntegration


def _check_ids(
    owners: AbstractSet[str], ids: Mapping[str, str], *, origin: str, owner_kind: str, id_kind: str
) -> None:
    """Raise ValueError when an entry names no owner of this kind or has a blank id."""
    unknown = sorted(ids.keys() - owners)
    if unknown:
        raise ValueError(f"{origin} names no {owner_kind}: {unknown}")
    blank = sorted(integration_id for integration_id, value in ids.items() if not value.strip())
    if blank:
        raise ValueError(f"{origin} has an empty {id_kind}: {blank}")


def check_auth_config_ids(
    integrations: Sequence[OAuthIntegration], auth_configs: Mapping[str, str], *, origin: str
) -> None:
    """Raise ValueError when an entry names no Composio integration or has a blank id."""
    _check_ids(
        {i.id for i in integrations if i.composio_config},
        auth_configs,
        origin=origin,
        owner_kind="Composio integration",
        id_kind="auth config id",
    )


def check_mcp_server_ids(server_ids: Mapping[str, str], *, origin: str) -> None:
    """Raise ValueError when an entry names no Composio-hosted MCP integration or has a blank id."""
    _check_ids(
        COMPOSIO_MCP_SERVER_IDS.keys(),
        server_ids,
        origin=origin,
        owner_kind="Composio-hosted MCP integration",
        id_kind="MCP server id",
    )


def composio_mcp_config(integration_id: str) -> MCPConfig:
    """Return the hosted MCP server config for integration_id on this instance's Composio project."""
    override = settings.COMPOSIO_MCP_SERVER_OVERRIDES.get(integration_id, "").strip()
    server_id = override or COMPOSIO_MCP_SERVER_IDS[integration_id]
    return MCPConfig(server_url=f"https://{COMPOSIO_MCP_HOST}/v3/mcp/{server_id}/mcp")
