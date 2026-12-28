"""The one key HIL stores a tool's per-user rules and cached verdict under.

A registry tool keys by its bare name. An MCP tool keys by its server and its
name on that server, mcp:<integration_id>:<mcp_server_name>: two servers
exposing the same name never share a rule, and the key survives the GAIA-side
collision rename (delete_item -> posthog_delete_item). A connector call keys by
its connector and command type, connector:<integration_id>:<command type>: one
"always allow" covers that one kind of change.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from langchain_core.tools import BaseTool

from app.constants.connectors import CONNECTOR_HIL_KEY_PREFIX
from app.constants.execute import MCP_TOOL_KEY_PREFIX
from app.constants.hil import GATE_COMPUTED_ARGUMENTS
from app.constants.mcp import MCP_INTEGRATION_ID_METADATA_KEY, MCP_SERVER_NAME_METADATA_KEY


@dataclass(frozen=True)
class MCPToolIdentity:
    """Which MCP server a tool lives on, and its name there."""

    integration_id: str
    server_name: str


@dataclass(frozen=True)
class ConnectorCommand:
    """One kind of connector call a remembered approval covers, e.g. "pr create" on a gh connector."""

    connector_id: str
    command_type: str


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
    return f"{MCP_TOOL_KEY_PREFIX}{mcp_tool.integration_id}:{mcp_tool.server_name}"


def connector_command_key(command: ConnectorCommand) -> str:
    """Return the key a connector command type's remembered approval is stored under."""
    return f"{connector_key_prefix(command.connector_id)}{command.command_type}"


def connector_key_prefix(connector_id: str) -> str:
    """Return what every remembered approval of one connector's commands starts with."""
    return f"{CONNECTOR_HIL_KEY_PREFIX}{connector_id}:"


def hil_tool_key(tool_name: str, mcp_tool: MCPToolIdentity | None) -> str:
    """Return the key a tool's override, never-auto rule and cached verdict are stored under."""
    if mcp_tool is None:
        return tool_name
    return mcp_tool_key(mcp_tool)


#: What joins an argument-keyed tool's name to the value its rule covers.
_ARGUMENT_KEY_SEPARATOR = ":"


@dataclass(frozen=True)
class RuleKey:
    """One key a user's rule for a tool is kept under, and the gate-computed value it covers (None: the whole tool)."""

    key: str
    value: str | None


def _keyed(tool_name: str, value: str) -> str:
    return f"{tool_name}{_ARGUMENT_KEY_SEPARATOR}{value}"


def rule_tool_name(key: str) -> str:
    """Return the tool a registry rule key names: browser_submit for browser_submit:send."""
    return key.partition(_ARGUMENT_KEY_SEPARATOR)[0]


def hil_call_key(
    tool_name: str, mcp_tool: MCPToolIdentity | None, args: Mapping[str, object]
) -> str:
    """Return the key one call's rules are read and written under: its tool's, split by an argument where it is keyed.

    A keyed argument the gate could not read (None) keys by the bare name, under
    which no rule is ever kept (check_rule_key): that call asks. Raises ValueError
    for any other value that is not a string.
    """
    keyed = GATE_COMPUTED_ARGUMENTS.get(tool_name)
    if keyed is None:
        return hil_tool_key(tool_name, mcp_tool)
    value = args.get(keyed.argument)
    if value is None:
        return hil_tool_key(tool_name, mcp_tool)
    if not isinstance(value, str) or not value:
        raise ValueError(
            f"{tool_name} call carries no {keyed.argument} to key its approval rules by"
        )
    return _keyed(tool_name, value)


def rule_keys(tool_name: str, mcp_tool: MCPToolIdentity | None) -> tuple[RuleKey, ...]:
    """Return every key a user's rule for a whole tool is kept under: one per allowable value of a gate-computed argument."""
    keyed = GATE_COMPUTED_ARGUMENTS.get(tool_name)
    if keyed is None:
        return (RuleKey(hil_tool_key(tool_name, mcp_tool), None),)
    return tuple(RuleKey(_keyed(tool_name, value), value) for value in sorted(keyed.allowable))


class NoRuleUnderKey(ValueError):
    """No rule can be kept under this key: an argument-keyed tool's bare key, or one whose value always asks."""


def check_rule_key(key: str) -> None:
    """Raise NoRuleUnderKey for a key the gate never reads a rule under (an argument-keyed tool's bare or always-asking key)."""
    tool_name, _, value = key.partition(_ARGUMENT_KEY_SEPARATOR)
    keyed = GATE_COMPUTED_ARGUMENTS.get(tool_name)
    if keyed is not None and value not in keyed.allowable:
        allowed = ", ".join(sorted(keyed.allowable))
        raise NoRuleUnderKey(
            f"{tool_name} keeps its rules per {keyed.argument} ({allowed}); any other asks every time"
        )


def parse_hil_tool_key(key: str) -> MCPToolIdentity | ConnectorCommand | None:
    """Return what a scoped key names, or None for a bare registry key; raise ValueError when malformed."""
    for prefix in (MCP_TOOL_KEY_PREFIX, CONNECTOR_HIL_KEY_PREFIX):
        if not key.startswith(prefix):
            continue
        owner, _, name = key.removeprefix(prefix).partition(":")
        if not owner or not name:
            raise ValueError(f"Malformed HIL tool key: {key}")
        if prefix == CONNECTOR_HIL_KEY_PREFIX:
            return ConnectorCommand(connector_id=owner, command_type=name)
        return MCPToolIdentity(integration_id=owner, server_name=name)
    return None
