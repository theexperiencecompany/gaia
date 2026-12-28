"""Resolve a tool name to a live BaseTool across every integration source.

Three sources, tried in cost order: the global registry (materialized internal
+ Composio tools), the per-user MCPClient (MCP tools never enter the global
registry — see retrieval._user_mcp_tools), and on-demand Composio
materialization (the provider catalog holds metadata only until a toolkit is
first used — see ToolRegistry.populate_provider_catalog).

``ResolvedTool.is_integration`` is the single classification of what a tool IS
(Composio/MCP vs internal). The sandbox route runs integration tools only —
internal tools need graph runtime the route doesn't have, and excluding them
also shrinks what a leaked token can reach.
"""

import asyncio
from typing import NamedTuple

from langchain_core.tools import BaseTool

from app.agents.tools.core.registry import ToolRegistry, get_tool_registry
from app.constants.execute import (
    COMPOSIO_CATALOG_LOOKUP_TIMEOUT_SECONDS,
    TICKET_NAMES,
    UNKNOWN_CATALOG_SLUG_CACHE_MAX,
)
from app.constants.log_tags import LogTag
from app.models.execute_models import ToolEffect
from app.services.composio.composio_service import get_composio_service
from app.services.mcp.mcp_client import mcp_tool_owner
from app.services.mcp.mcp_utils import canonical_tool_name_map
from shared.py.wide_events import log


class ResolvedTool(NamedTuple):
    name: str
    tool: BaseTool
    # True for Composio/MCP tools (the execute proxy's scope); False for
    # internal tools, which only run bound inside a graph.
    is_integration: bool
    # The MCP integration serving the tool, which its observed shape is kept under so a
    # private server's shapes reach only users who can resolve it; None for a catalog tool,
    # whose shape every user shares (a published MCP is one integration, shared by subscribers).
    mcp_integration_id: str | None = None
    declared_effect: ToolEffect | None = None
    # Whether an outside app may call it: its registry category's declaration; always for a
    # per-user MCP or on-demand Composio tool, which is the user's own integration.
    exposed: bool = False
    # Whether it is the agent's own turn machinery: its registry category's declaration.
    turn_machinery: bool = False


# Composio tools materialized on demand outside a toolkit registration; process
# lifetime, mirroring the registry's own semantics (tools are user-agnostic —
# the user attaches via config at invocation time).
_materialized_composio_tools: dict[str, BaseTool] = {}

# Slugs the catalog answered "no such tool" for. Same lifetime and reasoning as
# the positive cache above — see UNKNOWN_CATALOG_SLUG_CACHE_MAX for why a miss
# is worth remembering at all.
_unknown_composio_slugs: set[str] = set()


def is_catalog_slug(tool_name: str) -> bool:
    """Whether a name has a Composio catalog slug's ALLCAPS_SNAKE shape."""
    return tool_name.isupper()


async def resolve_tool(user_id: str | None, tool_name: str) -> ResolvedTool | None:
    """The canonical tool for a model-supplied name, or ``None`` if unknown."""
    if tool_name in TICKET_NAMES:
        # Ticket operations are control-plane, not tools: dispatch routes them
        # before resolution, and no provider registry may ever claim them.
        return None
    registry = await get_tool_registry()

    resolved = _from_registry(registry, tool_name)
    if resolved is not None:
        return resolved

    # Before the alias step: an MCP tool named list-windows is that tool, never list_windows.
    mcp_resolved = await _resolve_mcp_tool(user_id, tool_name)
    if mcp_resolved is not None:
        return mcp_resolved

    # Alias forms (dashes, casing) the model commonly emits.
    canonical = _registry_name_of_alias(registry, tool_name)
    if canonical is not None:
        resolved = _from_registry(registry, canonical)
        if resolved is not None:
            return resolved

    return await _materialize_composio_tool(tool_name)


def _registry_name_of_alias(registry: ToolRegistry, tool_name: str) -> str | None:
    return canonical_tool_name_map(set(registry.get_tool_names())).get(tool_name.replace("-", "_"))


async def canonical_tool_name(user_id: str | None, tool_name: str) -> str:
    """Return the name a call runs under, so a rule kept by name holds for run-connector as for run_connector.

    Only an alias of a registry tool costs a resolve; any other name comes back as given.
    """
    if "-" not in tool_name:
        return tool_name  # every registry tool is snake_case, so only a dash can alias one
    registry = await get_tool_registry()
    if (
        registry.get_tool_meta(tool_name) is not None
        or _registry_name_of_alias(registry, tool_name) is None
    ):
        return tool_name
    resolved = await resolve_tool(user_id, tool_name)
    return tool_name if resolved is None else resolved.name


async def find_tool(user_id: str | None, tool_name: str) -> ResolvedTool | None:
    """Resolve for a caller whose work goes on without the tool; a resolver failure is logged and reads as None.

    Only for opportunistic reads (retrieval, the loop guard's reuse): an escaped error once
    retry-looped select_tools to its recursion limit. A caller whose answer depends on the
    tool's identity, like an approval key, calls resolve_tool and lets the failure surface.
    """
    try:
        return await resolve_tool(user_id, tool_name)
    except Exception as e:
        log.warning(
            f"{LogTag.TOOL} tool resolution failed; proceeding without the tool",
            tool_name=tool_name,
            error=str(e),
            error_type=type(e).__name__,
        )
        return None


def _from_registry(registry: ToolRegistry, tool_name: str) -> ResolvedTool | None:
    meta = registry.get_tool_meta(tool_name)
    if meta is None:
        return None
    category = registry.get_category(registry.get_category_of_tool(meta.name))
    is_integration = bool(category is not None and category.require_integration)
    return ResolvedTool(
        name=meta.name,
        tool=meta.tool,
        is_integration=is_integration,
        declared_effect=meta.effect,
        exposed=category is not None and category.exposes(meta.name),
        turn_machinery=category is not None and category.turn_machinery,
    )


async def _resolve_mcp_tool(user_id: str | None, tool_name: str) -> ResolvedTool | None:
    if not user_id:
        return None
    owner = await mcp_tool_owner(str(user_id), tool_name)
    if owner is None:
        return None
    for tool in await owner.client.ensure_connected(owner.integration_id):
        if tool.name == tool_name:
            return ResolvedTool(
                name=tool.name,
                tool=tool,
                is_integration=True,
                mcp_integration_id=owner.integration_id,
                exposed=True,
            )
    return None


async def _materialize_composio_tool(tool_name: str) -> ResolvedTool | None:
    """Materialize one catalog tool by slug, without registering its whole toolkit."""
    cached = _materialized_composio_tools.get(tool_name)
    if cached is not None:
        return ResolvedTool(
            name=tool_name,
            tool=cached,
            is_integration=True,
            exposed=True,
        )
    # Anything else cannot be a Composio slug, and asking Composio for it
    # costs a network round-trip per model typo.
    if not is_catalog_slug(tool_name) or tool_name in _unknown_composio_slugs:
        return None
    async with asyncio.timeout(COMPOSIO_CATALOG_LOOKUP_TIMEOUT_SECONDS):
        tools = await get_composio_service().get_tools_by_name([tool_name])
    for tool in tools:
        if tool.name == tool_name:
            _materialized_composio_tools[tool_name] = tool
            log.info(
                f"{LogTag.TOOL} execute resolver: materialized catalog tool on demand",
                tool_name=tool_name,
            )
            return ResolvedTool(
                name=tool.name,
                tool=tool,
                is_integration=True,
                exposed=True,
            )
    if len(_unknown_composio_slugs) >= UNKNOWN_CATALOG_SLUG_CACHE_MAX:
        _unknown_composio_slugs.clear()
    _unknown_composio_slugs.add(tool_name)
    return None
