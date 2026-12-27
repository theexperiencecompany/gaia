"""Pure GAIA naming rules for MCP server tools (free of global ToolRegistry imports)."""

from typing import NamedTuple

from app.services.mcp.mcp_utils import gaia_tool_names


class ServerToolNames(NamedTuple):
    """One connected MCP integration's display name and its tools' server-side names."""

    source_name: str
    server_names: list[str]


def gaia_names_by_integration(
    server_tools: dict[str, ServerToolNames], reserved: set[str]
) -> dict[str, dict[str, str]]:
    """Per integration, server name -> GAIA name, unique across integrations.

    A name another integration also exposes is prefixed on both. Integrations are
    named in id order, so two sources sharing a prefix split it the same way whatever connected first.
    """
    exposed = {name for own in server_tools.values() for name in own.server_names}
    assigned: set[str] = set()
    names: dict[str, dict[str, str]] = {}
    for integration_id in sorted(server_tools):
        own = server_tools[integration_id]
        shared = {
            name
            for other_id, other in server_tools.items()
            if other_id != integration_id
            for name in other.server_names
        }
        names[integration_id] = gaia_tool_names(
            own.source_name, own.server_names, reserved, shared, taken=exposed | assigned
        )
        assigned.update(names[integration_id].values())
    return names


def index_tool_names(server: ServerToolNames, reserved: set[str]) -> dict[str, str]:
    """Server name -> the name the catalog indexes the tool under: shared by every user, so renamed only for GAIA's reserved names."""
    return gaia_tool_names(server.source_name, server.server_names, reserved, shared=())
