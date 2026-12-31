"""Tools service for managing and retrieving tool information.

get_available_tools is the single source for the tools a user can use: core
(no-integration) tools plus the tools of integrations in their workspace. It is
leak-safe (only the user's own added integrations, never another user's MCP) and
self-describing — each tool carries server-computed locked (added but not
connected), so the client never re-derives lock state. Per-user results cache
under tools:user:{user_id}:*, which the integration mutators bust via
USER_INTEGRATION_CACHE_PATTERNS.
"""

import asyncio
from dataclasses import dataclass

from app.agents.tools.core.registry import DESKTOP_TOOL_CATEGORY, get_tool_registry
from app.config.oauth_config import get_integration_by_id, get_integration_by_toolkit
from app.constants.cache import ONE_DAY_TTL
from app.constants.integrations import IntegrationStatus
from app.constants.log_tags import LogTag
from app.decorators.caching import Cacheable
from app.models.tools_models import ToolInfo, ToolsCategoryResponse, ToolsListResponse
from app.schemas.integrations.responses import IntegrationToolApproval
from app.services.hil.classification import (
    classified_description,
    known_source,
    mcp_destructive_hint,
)
from app.services.hil.tool_key import MCPToolIdentity, RuleKey, mcp_tool_identity, rule_keys
from app.services.integrations.user_integrations import get_user_integration_records
from app.services.mcp.mcp_tools_service import get_all_mcp_tools, get_integration_tools
from app.services.mcp.tool_naming import master_rename
from app.utils.request_coalescing import coalesce_request
from shared.py.wide_events import log


def get_integration_name(integration_id: str) -> str | None:
    integration = get_integration_by_id(integration_id.lower())
    return integration.name if integration is not None else None


async def get_available_tools(user_id: str | None = None) -> ToolsListResponse:
    """Return core tools plus the user's workspace integration tools, each tagged with locked.

    Anonymous callers (warmup) get core tools only. Per-user results are cached;
    the anonymous build is coalesced.
    """
    log.set(component="tools_service", operation="get_available_tools", user_id=user_id)
    if user_id is None:
        return await coalesce_request("global_tools", _build_tools_response)
    catalog: ToolsListResponse = await _get_user_tools_catalog(user_id)
    return catalog


@Cacheable(key_pattern="tools:user:{user_id}:catalog", ttl=ONE_DAY_TTL)
async def _get_user_tools_catalog(user_id: str) -> ToolsListResponse:
    return await _build_tools_response(user_id)


def filter_tools_response(
    response: ToolsListResponse,
    *,
    include_desktop: bool = False,
) -> ToolsListResponse:
    """Drop desktop-only tools unless the caller is the desktop client.

    Mirrors the chat endpoint's X-Client-Type gating. Applied per-request, post-cache.
    """
    if include_desktop:
        return response
    tools = [t for t in response.tools if t.category != DESKTOP_TOOL_CATEGORY]
    if len(tools) == len(response.tools):
        return response
    return ToolsListResponse(
        tools=tools,
        total_count=len(tools),
        categories=sorted({t.category for t in tools}),
    )


async def _workspace_integration_ids(user_id: str | None) -> tuple[set[str], set[str]]:
    """Return the lowercased (added, connected) integration ids of the user's workspace.

    added scopes which integration tools appear at all; connected decides locked vs unlocked.
    """
    added: set[str] = set()
    connected: set[str] = set()
    if not user_id:
        return added, connected
    for record in await get_user_integration_records(user_id):
        iid = record.integration_id.lower()
        added.add(iid)
        if record.status == IntegrationStatus.CONNECTED:
            connected.add(iid)
    return added, connected


async def _build_tools_response(user_id: str | None = None) -> ToolsListResponse:
    tool_infos: list[ToolInfo] = []
    seen_tool_names: set[str] = set()
    # Registry category ids can be upper/mixed case, records lowercase, so
    # membership tests go through `.lower()`.
    added, connected = await _workspace_integration_ids(user_id)
    tool_infos.extend(await _registry_tool_infos(added, connected, seen_tool_names))
    tool_infos.extend(await _mcp_tool_infos(user_id, added, connected, seen_tool_names))
    categories = {t.category for t in tool_infos}

    log.set(
        tools={
            "total_count": len(tool_infos),
            "locked_count": sum(1 for t in tool_infos if t.locked),
            "category_count": len(categories),
        }
    )
    return ToolsListResponse(
        tools=tool_infos,
        total_count=len(tool_infos),
        categories=sorted(categories),
    )


async def _registry_tool_infos(
    added: set[str], connected: set[str], seen_tool_names: set[str]
) -> list[ToolInfo]:
    """Return the registry's tools: core always, integration-backed only when in the workspace."""
    tool_infos: list[ToolInfo] = []
    tool_registry = await get_tool_registry()
    _categories = tool_registry.get_all_category_objects(ignore_categories=["delegation"])

    for category, category_obj in _categories.items():
        if category_obj.internal:
            continue
        requires_integration = category_obj.require_integration
        cat_id = category.lower()
        # Integration-backed tools only surface for integrations in the workspace;
        # core tools (no integration) are always available.
        if requires_integration and cat_id not in added:
            continue
        locked = requires_integration and cat_id not in connected
        for tool in category_obj.tools:
            if tool.name in seen_tool_names:
                log.debug(f"{LogTag.TOOL} Skipping duplicate tool from registry", name=tool.name)
                continue
            seen_tool_names.add(tool.name)
            tool_infos.append(
                ToolInfo(
                    name=tool.name,
                    category=category,
                    display_name=get_integration_name(category)
                    or category.replace("_", " ").title(),
                    icon_url=None,
                    requires_integration=requires_integration,
                    locked=locked,
                )
            )
    return tool_infos


async def _mcp_tool_infos(
    user_id: str | None, added: set[str], connected: set[str], seen_tool_names: set[str]
) -> list[ToolInfo]:
    """Return the MCP tools (platform + custom) of integrations in the user's workspace."""
    tool_infos: list[ToolInfo] = []
    # MCP tools live only in the global store. Scoping to the workspace here is
    # also the leak guard: an entry the user hasn't added — a platform MCP they
    # never connected, or another user's custom MCP — is skipped.
    try:
        global_mcp_tools = await get_all_mcp_tools()
    except Exception as e:
        log.warning(
            f"{LogTag.TOOL} Failed to fetch MCP tools",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )
        global_mcp_tools = {}

    for integration_id, data in global_mcp_tools.items():
        iid = integration_id.lower()
        if iid not in added:
            continue
        display_name = (
            data.name
            or get_integration_name(integration_id)
            or integration_id.replace("_", " ").title()
        )
        icon_url = data.icon_url
        locked = iid not in connected
        for stored_tool in data.tools:
            tool_name = stored_tool.name
            if tool_name in seen_tool_names:
                log.debug(
                    f"{LogTag.TOOL} Skipping duplicate tool from custom MCP",
                    integration_id=integration_id,
                    tool_name=tool_name,
                )
                continue
            seen_tool_names.add(tool_name)
            tool_infos.append(
                ToolInfo(
                    name=tool_name,
                    category=integration_id,
                    display_name=display_name,
                    icon_url=icon_url,
                    requires_integration=True,
                    locked=locked,
                )
            )
    return tool_infos


async def get_tools_by_category(category: str) -> ToolsCategoryResponse:
    tool_registry = await get_tool_registry()
    category_obj = tool_registry.get_category(category)

    if not category_obj or category_obj.internal:
        return ToolsCategoryResponse(category=category, tools=[], count=0)

    tool_infos = []
    for tool in category_obj.tools:
        tool_info = ToolInfo(
            name=tool.name,
            category=category,
            display_name=get_integration_name(category) or category.replace("_", " ").title(),
        )
        tool_infos.append(tool_info)

    return ToolsCategoryResponse(category=category, tools=tool_infos, count=len(tool_infos))


async def get_tool_categories() -> dict[str, int]:
    category_counts: dict[str, int] = {}
    tool_registry = await get_tool_registry()
    all_categories = tool_registry.get_all_category_objects()

    for category_name, category_obj in all_categories.items():
        if category_obj.internal:
            continue
        category_counts[category_name] = len(category_obj.tools)

    return category_counts


@dataclass(frozen=True)
class ListedTool:
    """One tool an integration lists: the keys a user's rule on it lands under, and what the gate reads."""

    name: str
    description: str | None
    rules: tuple[RuleKey, ...]
    destructive_hint: bool | None = None
    mcp_tool: MCPToolIdentity | None = None


async def list_integration_tools(integration_id: str) -> list[ListedTool]:
    """Return one integration's tools from the registry catalog, else the MCP store.

    Stored MCP names are the server's own names, which the gate's rule key is built from.
    """
    tool_registry = await get_tool_registry()
    for name, category_obj in tool_registry.get_all_category_objects().items():
        if category_obj.internal or name.lower() != integration_id.lower():
            continue
        # A browser_submit has one rule key per kind a user may allow; a no-auth MCP's
        # tools keep their server identity.
        return [
            ListedTool(
                name=tool.name,
                description=classified_description(tool.tool),
                rules=rule_keys(tool.name, mcp_tool_identity(tool.tool)),
                destructive_hint=mcp_destructive_hint(tool.tool),
                mcp_tool=mcp_tool_identity(tool.tool),
            )
            for tool in category_obj.tools
        ]

    stored = await get_integration_tools(integration_id)
    renamed = [tool.name for tool in stored if master_rename(tool) is not None]
    if renamed:
        # Master stored its GAIA rename, not the server's name, so a key built from it
        # would never match the gate's; a reconnect (or the restore script) rewrites the list.
        log.warning(
            f"{LogTag.TOOL} Stored MCP tool list holds renames; those tools are not listed",
            integration_id=integration_id,
            tools=renamed,
        )
    # A Composio toolkit no call has registered yet lists from the store too; its tools are no MCP server's.
    composio = get_integration_by_toolkit(integration_id) is not None
    listed: list[ListedTool] = []
    for tool in stored:
        if not tool.name or tool.name in renamed:
            continue
        identity = (
            None
            if composio
            else MCPToolIdentity(integration_id=integration_id, server_name=tool.name)
        )
        listed.append(
            ListedTool(
                name=tool.name,
                description=tool.description,
                rules=rule_keys(tool.name, identity),
                mcp_tool=identity,
            )
        )
    return listed


async def get_integration_tool_list(integration_id: str) -> list[IntegrationToolApproval]:
    """Return one row per rule key of an integration's tools; destructive is whether the gate asks by default.

    The default is the gate's known reading (known_source), which never calls the model: a
    tool no call has classified yet asks, as the gate does until it learns otherwise.
    """
    rows = await asyncio.gather(
        *(_approval_rows(tool) for tool in await list_integration_tools(integration_id))
    )
    return [row for tool_rows in rows for row in tool_rows]


async def _approval_rows(tool: ListedTool) -> list[IntegrationToolApproval]:
    guard = await known_source(
        tool.name,
        tool.description or "",
        destructive_hint=tool.destructive_hint,
        mcp_tool=tool.mcp_tool,
    )
    return [
        IntegrationToolApproval(
            name=tool.name,
            description=tool.description,
            destructive=guard is not None,
            approval_key=rule.key,
            rule_value=rule.value,
        )
        for rule in tool.rules
    ]
