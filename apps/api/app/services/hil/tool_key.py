"""The one key HIL stores a tool's per-user rules and cached verdict under.

A registry tool keys by its bare name. An MCP tool keys by its server and its
name on that server, mcp:<integration_id>:<mcp_server_name>: two servers
exposing the same name never share a rule, and the key survives the GAIA-side
collision rename (delete_item -> posthog_delete_item). run_on_device keys per
device, run_on_device:<device_id>, so trusting one machine never trusts another.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field, ValidationError

from app.constants.device_bridge import RUN_ON_DEVICE_TOOL
from app.constants.execute import MCP_SHAPE_SCOPE_PREFIX
from app.constants.mcp import MCP_INTEGRATION_ID_METADATA_KEY, MCP_SERVER_NAME_METADATA_KEY


@dataclass(frozen=True)
class MCPToolIdentity:
    """Which MCP server a tool lives on, and its name there."""

    integration_id: str
    server_name: str


def mcp_tool_identity(tool: BaseTool | None) -> MCPToolIdentity | None:
    """Return the server identity MCPClient stamped on a tool, or None for a non-MCP tool.

    Raises ValueError for a tool stamped with an integration but no server name.
    """
    metadata = getattr(tool, "metadata", None)
    if not isinstance(metadata, dict):
        return None
    integration_id = metadata.get(MCP_INTEGRATION_ID_METADATA_KEY)
    if not isinstance(integration_id, str) or not integration_id:
        return None
    server_name = metadata.get(MCP_SERVER_NAME_METADATA_KEY)
    if not isinstance(server_name, str) or not server_name:
        raise ValueError(
            f"MCP tool from {integration_id} carries no {MCP_SERVER_NAME_METADATA_KEY}"
        )
    return MCPToolIdentity(integration_id=integration_id, server_name=server_name)


def mcp_tool_key(mcp_tool: MCPToolIdentity) -> str:
    """Return the key an MCP tool's rules are stored under: its server and its name there."""
    return f"{MCP_SHAPE_SCOPE_PREFIX}{mcp_tool.integration_id}:{mcp_tool.server_name}"


class _RunOnDeviceTarget(BaseModel):
    """The one run_on_device argument the HIL key reads."""

    device_id: str = Field(min_length=1)


def run_on_device_id(tool_name: str, args: Mapping[str, object] | None) -> str | None:
    """Return the device a run_on_device call targets, or None for any other call or a missing id."""
    if tool_name != RUN_ON_DEVICE_TOOL or not args:
        return None
    try:
        return _RunOnDeviceTarget.model_validate(args).device_id
    except ValidationError:
        return None


def hil_tool_key(
    tool_name: str, mcp_tool: MCPToolIdentity | None, args: Mapping[str, object] | None = None
) -> str:
    """Return the key a tool's override, never-auto rule and cached verdict are stored under.

    args are the call's arguments; only run_on_device reads them, for its device.
    """
    if mcp_tool is not None:
        return mcp_tool_key(mcp_tool)
    device_id = run_on_device_id(tool_name, args)
    if device_id is not None:
        return f"{RUN_ON_DEVICE_TOOL}:{device_id}"
    return tool_name


def parse_hil_tool_key(key: str) -> MCPToolIdentity | None:
    """Return the MCP identity a scoped key names, or None for a bare registry key."""
    if not key.startswith(MCP_SHAPE_SCOPE_PREFIX):
        return None
    integration_id, _, server_name = key.removeprefix(MCP_SHAPE_SCOPE_PREFIX).partition(":")
    if not integration_id or not server_name:
        raise ValueError(f"Malformed HIL tool key: {key}")
    return MCPToolIdentity(integration_id=integration_id, server_name=server_name)
