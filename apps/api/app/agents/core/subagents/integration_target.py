"""Resolve an integration id or short name to its platform subagent, connector or custom MCP, without touching connections."""

from pydantic import BaseModel, ConfigDict

from app.agents.core.subagents.registry import get_subagent_by_id
from app.config.oauth_config import get_integration_by_id
from app.constants.connectors import MANAGED_BY_CONNECTOR
from app.db.repositories.integrations import integration_repository
from app.models.mcp_config import MCPConfig
from app.models.subagent_models import Subagent
from app.services.integrations.catalog_lookup import catalog_connectors_named


class CustomMcpSubagent(BaseModel):
    """A user's custom MCP integration, projected from its integrations document."""

    model_config = ConfigDict(extra="ignore")

    id: str = ""
    name: str | None = None
    source: str | None = None
    mcp_config: MCPConfig | None = None
    icon_url: str | None = None
    subagent_config: None = None


class ConnectorTarget(BaseModel):
    """A connector: the agent drives it through run_connector, never through tools of its own."""

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    source: str


IntegrationTarget = Subagent | CustomMcpSubagent | ConnectorTarget


async def get_integration_target(integration_id: str) -> IntegrationTarget | None:
    """Resolve an integration id or short_name to a platform subagent, a connector or a custom MCP.

    Platform/built-in integrations come from the in-memory registry, catalog connectors
    from the code catalog; custom MCPs come from the integrations repository, which
    caches the lookup.
    """
    search_id = integration_id.lower().strip()

    subagent = get_subagent_by_id(search_id)
    if subagent:
        return subagent

    platform = get_integration_by_id(search_id)
    if platform is not None and platform.connector_config is not None:
        return ConnectorTarget(id=platform.id, name=platform.name, source="platform")

    custom = await integration_repository.find_by_id_prefix_or_name(search_id)
    if custom is None:
        # A name several connectors share is the agent's to settle: the caller lists them.
        named = catalog_connectors_named(search_id)
        if len(named) != 1:
            return None
        return ConnectorTarget(id=named[0].id, name=named[0].name, source="platform")
    if custom.managed_by == MANAGED_BY_CONNECTOR:
        return ConnectorTarget(id=custom.integration_id, name=custom.name, source=custom.source)
    return CustomMcpSubagent(
        id=custom.integration_id,
        name=custom.name,
        source=custom.source,
        mcp_config=custom.mcp_config,
        icon_url=custom.icon_url,
    )
