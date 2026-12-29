"""
Tool Retrieval Functions for Agent Tool Discovery & Binding.

This module provides the retrieve_tools function factory that supports:
- Semantic search for tool discovery (query mode)
- Exact tool binding (exact_tool_names mode)
- Namespace filtering for user's connected integrations
- Subagent filtering based on user's connected integrations
"""

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence, Set as AbstractSet
from dataclasses import dataclass, field
import json
import textwrap
from typing import (
    Annotated,
    NamedTuple,
    NotRequired,
    TypeAlias,
    TypedDict,
    cast,
)

from langchain_core.runnables import RunnableConfig
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.prebuilt import InjectedStore
from langgraph.store.base import BaseStore, SearchItem, SearchOp
from pydantic import Field

from app.agents.core.subagents.active_integrations import get_active
from app.agents.core.subagents.integration_resolution import is_per_user_mcp
from app.agents.core.subagents.integration_target import (
    CustomMcpSubagent,
    get_integration_target,
)
from app.agents.core.subagents.registry import get_subagent_by_id, providers_named_in
from app.agents.prompts.todo_prompts import TODO_SYSTEM_PROMPT
from app.agents.prompts.tools_by_name import TRACKED_TODO_TOOL_NAMES
from app.agents.tools.core.registry import (
    DESKTOP_TOOL_CATEGORY,
    DESKTOP_TOOL_SPACE,
    ToolRegistry,
    get_tool_registry,
)
from app.agents.tools.execute.effect import tool_effect
from app.agents.tools.execute.exposure import exposure_refusal
from app.agents.tools.execute.resolver import find_tool, is_catalog_slug, resolve_tool
from app.agents.tools.execute.schema_docs import render_tool_doc
from app.agents.tools.execute.tool_info import contract_from, tool_contract
from app.agents.tools.research_tool import deep_research
from app.agents.tools.webpage_tool import fetch_webpages, web_search_tool
from app.config.oauth_config import all_integrations, get_integration_by_tool_slug
from app.config.settings import settings
from app.constants.catalog import SUBAGENTS_NAMESPACE
from app.constants.execute import (
    EXPOSED_TOOL_DESCRIPTION_MAX_CHARS,
    EXPOSED_TOOL_SEARCH_LIMIT,
    RETURNS_INLINE_MAX_CHARS,
    SEARCH_LOADS_MAX_CHARS,
    SEARCH_LOADS_MAX_TOOLS,
)
from app.constants.log_tags import LogTag
from app.db.vector.catalog_store import get_catalog_store
from app.db.vector.public_integration_store import search_public_integrations
from app.helpers.namespace_utils import derive_integration_namespace
from app.models.agent_models import AgentConfigurable, agent_configurable, get_user_id
from app.models.chat_models import ConversationSource
from app.models.execute_models import ExposedTool
from app.models.integration_models import PublicIntegrationSearchHit
from app.models.subagent_models import Subagent
from app.override.langgraph_bigtool.utils import RetrieveToolsResult
from app.services.integrations.integration_resolver import IntegrationResolver
from app.services.integrations.integration_service import (
    get_user_available_tool_namespaces,
)
from app.services.integrations.user_integrations import get_user_integrations
from app.services.mcp.mcp_client import get_mcp_client
from app.services.mcp.mcp_utils import canonical_tool_name_map
from app.services.mcp.tool_naming import live_names_by_index_key, reserved_tool_names
from app.services.oauth.oauth_service import (
    check_multiple_integrations_status,
    get_all_integrations_status,
)
from app.utils.log_identifiers import user_text_shape
from shared.py.wide_events import log

WEBPAGE_TOOLS = [web_search_tool.name, fetch_webpages.name, deep_research.name]

_CATALOG_PREVIEW_SIZE = 10
_INTEGRATION_PREFIX = "integration:"
# Discovery pointer to an MCP integration (platform or custom) the model loads
# with activate_integration; the ("subagents",) store namespace holds their docs.
_MCP_INTEGRATION_PREFIX = "mcp_integration:"
# the tool catalog keys static platform-MCP pointer docs "subagent:<id>".
_STATIC_POINTER_KEY_PREFIX = "subagent:"
_POINTER_PREFIXES = (_MCP_INTEGRATION_PREFIX, _INTEGRATION_PREFIX)
_TargetIntegration: TypeAlias = Subagent | CustomMcpSubagent
# How both schema-doc surfaces (startup preload, binding mode) tell the model to run them.
_EXECUTE_DOCS_INSTRUCTION = (
    "They are NOT bound as callable tools — do NOT call them by name. Build `data` "
    "from each schema below and call "
    'execute(task_description="...", tool_name="<NAME>", data={...}):'
)


class _UnconnectedIntegration(NamedTuple):
    """An integration a retrieve_tools call needs that the user has not connected."""

    id: str
    name: str


def _not_connected_line(
    integration: _UnconnectedIntegration, background: bool, tool_names: Sequence[str] = ()
) -> str:
    """The one definitive answer for an unconnected integration, in either mode.

    Searching again or re-requesting its tools cannot connect it; a live run
    loops through both until its recursion limit when told anything else.
    """
    requested = f" ({', '.join(tool_names)})" if tool_names else ""
    lead = (
        f"{integration.name} needs to be connected: none of its tools{requested} can run "
        "until the user connects it, so do not search for or re-request them."
    )
    if background:
        return (
            f"{lead} This is a background run and no user is present to connect it: record "
            f"in your result that {integration.name} is not connected, then carry on with the "
            "rest of the task."
        )
    return (
        f'{lead} Call activate_integration(integration_id="{integration.id}") once: that '
        "shows the user the connect card."
    )


async def _unconnected_for_tools(
    user_id: str | None, tool_names: Sequence[str]
) -> dict[str, _UnconnectedIntegration]:
    """Map each Composio tool name whose integration the user has not connected to it."""
    integrations = {
        name: integration
        for name in tool_names
        if (integration := get_integration_by_tool_slug(name)) is not None
    }
    if not user_id or not integrations:
        return {}
    connected = await check_multiple_integrations_status(
        list({integration.id for integration in integrations.values()}), user_id
    )
    return {
        name: _UnconnectedIntegration(integration.id, integration.name)
        for name, integration in integrations.items()
        if not connected[integration.id]
    }


async def _unconnected_named_in(
    user_id: str | None, query: str | None
) -> list[_UnconnectedIntegration]:
    """The provider integrations a discovery query names that the user has not connected.

    Covers the integrations whose connection lives in the OAuth status map;
    MCP integrations surface as activate_integration pointers instead, and that
    call gates on their MCP token store.
    """
    if not user_id or not query:
        return []
    providers = [provider for provider in providers_named_in(query) if provider.managed_by != "mcp"]
    if not providers:
        return []
    connected = await check_multiple_integrations_status(
        [provider.id for provider in providers], user_id
    )
    return [
        _UnconnectedIntegration(provider.id, provider.name)
        for provider in providers
        if not connected[provider.id]
    ]


def _is_execute_routed(tool_registry: ToolRegistry, name: str, mcp_tool_names: set[str]) -> bool:
    """Whether this tool runs through the execute proxy instead of binding.

    Integration tools — Composio (categories with ``require_integration``) and
    per-user MCP tools — are proxied; internal tools still bind. This is the
    permanent classification of the cutover, not a migration flag.
    """
    if name in mcp_tool_names:
        return True
    category = tool_registry.get_category(tool_registry.get_category_of_tool(name))
    return category is not None and category.require_integration


async def _render_proxied_docs(
    user_id: str | None, names: list[str], *, compact_header: bool = False
) -> list[str]:
    docs: list[str] = []
    for name in names:
        resolved = await find_tool(user_id, name)
        if resolved is None:
            log.warning(
                f"{LogTag.TOOL} retrieve_tools: proxied tool vanished between "
                "validation and doc rendering",
                tool_name=name,
            )
            continue
        if settings.ENABLE_INLINE_TOOL_RETURNS:
            docs.append(
                render_tool_doc(
                    await tool_contract(resolved),
                    RETURNS_INLINE_MAX_CHARS,
                    compact_header=compact_header,
                )
            )
        else:
            docs.append(
                render_tool_doc(contract_from(resolved, None), None, compact_header=compact_header)
            )
    return docs


def partition_startup_tools(
    tool_registry: ToolRegistry,
    declared_names: list[str] | None,
    mcp_tool_names: set[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Partition declared startup tools into ``(bind_now, preload_names)``.

    Pure classification — no I/O, so graph construction reuses the registry
    it already holds instead of fetching a second one. Integration tools
    (Composio ``require_integration`` categories and per-user MCP) preload as
    schema docs for ``execute`` and are never bound; everything else binds as
    before. Declaration order of each side is preserved.
    """
    if not declared_names:
        return [], []
    mcp_tool_names = mcp_tool_names or set()
    bind: list[str] = []
    preload: list[str] = []
    for name in dict.fromkeys(declared_names):
        if _is_execute_routed(tool_registry, name, mcp_tool_names):
            preload.append(name)
        else:
            bind.append(name)
    return bind, preload


async def split_startup_tools(
    user_id: str | None,
    declared_names: list[str] | None,
    mcp_tool_names: set[str] | None = None,
) -> tuple[list[str], list[str]]:
    """``partition_startup_tools`` with registry and MCP names resolved, for callers holding no registry."""
    if not declared_names:
        return [], []
    tool_registry = await get_tool_registry()
    if mcp_tool_names is None:
        mcp_tool_names = (await _user_mcp_tools(user_id)).names
    return partition_startup_tools(tool_registry, declared_names, mcp_tool_names)


async def render_preload_block(user_id: str | None, preload_names: list[str]) -> str:
    """Schema docs for preloaded tools, for direct injection into context.

    The same docs ``retrieve_tools`` returns in binding mode, under a header
    saying they are preloaded — NOT bound — and run via ``execute``. Returns
    ``""`` when nothing renders; unresolvable names degrade per-name inside
    ``_render_proxied_docs``.
    """
    docs = await _render_proxied_docs(user_id, list(preload_names), compact_header=True)
    if not docs:
        return ""
    header = (
        f"{len(docs)} integration tool(s) preloaded (? = optional). {_EXECUTE_DOCS_INSTRUCTION}"
    )
    return header + "\n\n" + "\n\n".join(docs)


class _UserMcpTools(NamedTuple):
    """The live names of the user's MCP tools, and how activated namespaces' catalog keys map onto them."""

    names: set[str]
    # The catalog indexes a tool under one name for every user; a collision with
    # another of this user's servers prefixes the live name per user.
    live_by_index_key: dict[str, dict[str, str]]


async def _user_mcp_tools(
    user_id: str | None, active_targets: Mapping[str, _TargetIntegration] | None = None
) -> _UserMcpTools:
    """Tool names held by the user's MCPClient, plus those of MCPs activated in this conversation.

    Per-user MCP tools live outside the global ToolRegistry. Only the
    conversation's activated MCP integrations are (re)connected via
    ``ensure_connected``; every other integration contributes only what is already
    warm, so discovery never opens connections it was not asked for.
    """
    tools = _UserMcpTools(names=set(), live_by_index_key={})
    if not user_id:
        return tools
    try:
        mcp_client = await get_mcp_client(user_id=str(user_id))
        for integration_tools in (await mcp_client.named_tools()).values():
            tools.names.update(t.name for t in integration_tools)
    except Exception as e:
        log.warning(
            f"{LogTag.TOOL} _user_mcp_tools failed",
            user_id=user_id,
            error_type=type(e).__name__,
        )
        return tools
    activated = [target for target in (active_targets or {}).values() if is_per_user_mcp(target)]
    reserved = await reserved_tool_names() if activated else set()
    for target in activated:
        try:
            live = await mcp_client.ensure_connected(target.id)
        except Exception:
            # One unreachable activated server must not blank discovery for the rest;
            # log.warning stamps the handled exception as error/error_type.
            log.warning(
                f"{LogTag.TOOL} Activated MCP integration unreachable; its tools are not listed",
                integration_id=target.id,
            )
            continue
        tools.names.update(t.name for t in live)
        if live and (tool_space := await _target_tool_space(target)):
            tools.live_by_index_key[tool_space] = live_names_by_index_key(live, reserved)
    return tools


def _is_platform_tool_space(tool_space: str) -> bool:
    """True if `tool_space` belongs to a hardcoded platform integration.

    Platform integrations (github, gmail, slack, ...) are defined in
    OAUTH_INTEGRATIONS and have a fixed `subagent_config.tool_space`.
    Their tool descriptions are not user-owned, so it is safe to search
    them without checking that the caller's `user_namespaces` lists them.

    Custom MCPs and user-added integrations have dynamic, user-owned
    namespaces (e.g. URL-derived). Those MUST stay gated by user_namespaces
    so one user cannot search another user's MCP tools.
    """
    return any(
        integration.available is True
        and integration.subagent_config is not None
        and integration.subagent_config.tool_space == tool_space
        for integration in all_integrations()
    )


# ---------------------------------------------------------------------------
# retrieve_tools docstring (doubles as LLM-facing tool description)
# ---------------------------------------------------------------------------

_RETRIEVE_TOOLS_BASE_DOC = """\
Discover/load tools. Pass ONE of `query` or `exact_tool_names`.

query: plain-words intent + app ("list github pull requests", never ids/slugs); combine intents in one query. Do not re-search unless hits are irrelevant.

exact_tool_names: load all known names in ONE call (skip tools already listed with args).
- ALLCAPS/MCP tools return args schemas; run via execute(task_description, tool_name, data={...}) (fix & retry once on invalid_args; inspect unknown return shapes via get_tool_schema("NAME") or gaia.schema("NAME")).
- snake_case internal tools become directly callable. Unknown names are reported; do not retry verbatim.
"""


class ScoredToolHit(TypedDict):
    """One ranked discovery hit, threaded from a search result to the final list.

    ``id`` is a tool name; ``score`` is the backing store's relevance, absent
    on stores that don't rank.
    """

    id: str
    score: float | None


# One search-fan-out entry: the store's SearchItems, or the public-integration hits.
SearchTaskResult: TypeAlias = list[SearchItem] | list[PublicIntegrationSearchHit]


class _SubagentPointerValue(TypedDict, total=False):
    """The stored value of a subagents-namespace pointer doc, as far as retrieval reads it."""

    name: str
    source: str


class _DiscoveredTool(TypedDict):
    """One tools_to_bind entry of the discovery payload the model reads."""

    name: str
    source: str
    needs_approval: NotRequired[bool]


@dataclass(frozen=True)
class _RetrievalScope:
    """Who one retrieve_tools call runs for, from where, which tool spaces it may reach, and what it may load.

    bindable is what the caller's graph can call; None when that is the whole registry.
    """

    user_id: str
    tool_space: str
    include_subagents: bool
    include_desktop: bool = False
    background: bool = False
    conversation_id: str | None = None
    bindable: AbstractSet[str] | None = None


@dataclass(frozen=True)
class _HitFilter:
    """Which store hits one discovery search may surface.

    connected_integration_ids are the integrations the caller is connected to;
    a custom MCP pointer to any other never surfaces. mcp_live_names maps an
    activated MCP namespace's catalog keys to the user's live tool names.
    """

    include_subagents: bool
    connected_integration_ids: set[str] = field(default_factory=set)
    tool_space: str = "general"
    active_namespaces: set[str] | None = None
    mcp_live_names: Mapping[str, Mapping[str, str]] = field(default_factory=dict)


@dataclass
class _BindingTriage:
    """exact_tool_names sorted by whether, and under which name, they can bind."""

    validated: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    out_of_scope: list[str] = field(default_factory=list)
    # requested name -> canonical name, for the aliases we silently resolved
    renamed: dict[str, str] = field(default_factory=dict)
    # integration ids of discovery pointers passed as tool names
    pointers: list[str] = field(default_factory=list)


class _LoadedMatches(NamedTuple):
    """The best matches a search loaded: the internal tools it bound, and the integration tools' docs by name."""

    bound: Sequence[str]
    docs: Mapping[str, str]


class _RankedHits(NamedTuple):
    """The deduplicated top hits of a discovery search, how many candidates they beat, and those it loaded."""

    tools: list[str]
    total_candidates: int
    limit: int
    loaded: _LoadedMatches = _LoadedMatches((), {})
    connected_to_activate: Sequence[tuple[str, str]] = ()


class _SearchHitStats(NamedTuple):
    """Raw-hit counts across the search fan-out, for the wide event."""

    catalog_hits: int
    public_hits: int
    per_namespace_hits: dict[str, int]
    catalog_preview: list[str]


async def _resolve_connected_subagents(user_id: str) -> dict[str, str | None]:
    """Map connected integration id -> display name. Platform/internal names come
    from the in-memory registry; custom MCP names from the cached user-integration
    list (one read), avoiding an uncached per-MCP lookup on this hot path."""
    status = await get_all_integrations_status(user_id)
    connected: dict[str, str | None] = {}
    custom_connected_ids: list[str] = []
    for integration_id, is_connected in status.items():
        if not is_connected:
            continue
        platform = get_subagent_by_id(integration_id)
        if platform:
            connected[platform.id] = platform.name
        else:
            custom_connected_ids.append(integration_id)

    if custom_connected_ids:
        user_ints = await get_user_integrations(user_id)
        names = {r.integration_id: r.integration.name for r in user_ints.integrations}
        for cid in custom_connected_ids:
            connected[cid] = names.get(cid)

    return connected


async def _get_user_context(
    user_id: str | None,
    tool_space: str,
    include_subagents: bool = True,
) -> tuple[set[str], dict[str, str | None]]:
    """Get user's available namespaces and connected integrations.

    When include_subagents is False, skips the connected-integrations lookup
    entirely — no integration queries. ``connected_integrations`` labels
    discovery's tool entries with their source; it is not a subagent surface.

    Returns:
        Tuple of (user_namespaces, connected_integrations) where
        connected_integrations maps canonical integration id -> display name.
    """
    # "general" is always available; tool_space is seeded only for platform
    # integrations (OAUTH_INTEGRATIONS) — a custom MCP's namespace is user-scoped
    # and must come from user_namespaces, or one user could search another's tools.
    user_namespaces: set[str] = {"general"}
    if _is_platform_tool_space(tool_space):
        user_namespaces.add(tool_space)

    connected_integrations: dict[str, str | None] = {}

    if not user_id:
        return user_namespaces, connected_integrations

    try:
        # Union (not assign) so platform seeds survive cache contents.
        # Custom MCP namespaces only enter via the cache lookup, which is
        # the user-scoped source of truth — these still gate tool search.
        user_namespaces |= (await get_user_available_tool_namespaces(user_id)).namespaces

        if include_subagents:
            connected_integrations = await _resolve_connected_subagents(user_id)
            log.info(
                f"{LogTag.TOOL} User connected subagents",
                user_id=user_id,
                connected_integrations=sorted(set(connected_integrations)),
            )

        log.info(
            f"{LogTag.TOOL} User namespaces resolved", user_id=user_id, namespaces=user_namespaces
        )
    except Exception as e:
        log.warning(f"{LogTag.TOOL} Failed to get user namespaces", error_type=type(e).__name__)

    return user_namespaces, connected_integrations


async def _active_integration_targets(conversation_id: str | None) -> dict[str, _TargetIntegration]:
    """Resolved targets of the integrations activated in this conversation.

    A stamped id that no longer resolves is dropped with a warning rather than searched blind.
    """
    targets: dict[str, _TargetIntegration] = {}
    for integration_id in sorted(await get_active(conversation_id)):
        target = await get_integration_target(integration_id)
        if target is None:
            log.warning(
                f"{LogTag.TOOL} Activated integration no longer resolves; not searching it",
                integration_id=integration_id,
            )
            continue
        targets[integration_id] = target
    return targets


async def _target_tool_space(target: _TargetIntegration) -> str | None:
    if isinstance(target, CustomMcpSubagent):
        # The derivation get_user_available_tool_namespaces uses, so the entitlement gate matches.
        server_url = await IntegrationResolver.get_server_url(target.id)
        return derive_integration_namespace(target.id, server_url, is_custom=True)
    return target.config.tool_space or None


async def _active_tool_spaces(active_targets: Mapping[str, _TargetIntegration]) -> set[str]:
    """Tool spaces of the conversation's activated integrations."""
    spaces: set[str] = set()
    for target in active_targets.values():
        if tool_space := await _target_tool_space(target):
            spaces.add(tool_space)
    return spaces


def _search_op(namespace: str, query: str, limit: int) -> SearchOp:
    return SearchOp((namespace,), None, limit, 0, query)


def _build_search_ops(
    query: str,
    scope: _RetrievalScope,
    user_namespaces: set[str],
    limit: int,
    active_namespaces: set[str] | None = None,
) -> list[SearchOp]:
    """Build the store searches one retrieval runs, one per namespace it may reach.

    The `tool_space in user_namespaces` gate is the security boundary that
    keeps a user from searching another user's custom MCP tools. We never
    bypass it here — _get_user_context is responsible for ensuring
    user_namespaces contains tool_space whenever the caller is entitled
    to search it (always for platform integrations, only when the user
    has the integration connected for custom MCPs).
    """
    tool_space = scope.tool_space
    search_ops: list[SearchOp] = []

    # Search in tool_space
    if tool_space in user_namespaces or tool_space == "general":
        log.info(f"{LogTag.TOOL} Adding search for tool space", tool_space=tool_space)
        search_ops.append(_search_op(tool_space, query, limit))
    else:
        # Caller is in a scoped agent whose namespace they don't own. This is
        # unusual — usually it means a stale cache or a misrouted scope.
        # We refuse the search rather than leak another user's tool index.
        log.warning(
            f"{LogTag.TOOL} retrieve_tools refused search: tool_space not in user_namespaces",
            tool_space=tool_space,
            user_namespaces=sorted(user_namespaces),
        )

    # For subagents, also search 'general' namespace with a small limit
    # so core tools (e.g. webpage tools) are still discoverable.
    if tool_space != "general":
        log.info(f"{LogTag.TOOL} Adding search for general namespace (limited to 5 for core tools)")
        search_ops.append(_search_op("general", query, 5))

    # Namespaces activated in-conversation join the search under the same
    # entitlement gate: a stamp names an integration, not a right to its index,
    # so a custom namespace is searched only when user_namespaces lists it.
    for namespace in sorted(active_namespaces or ()):
        if namespace in {tool_space, "general"}:
            continue
        if namespace not in user_namespaces and not _is_platform_tool_space(namespace):
            log.warning(
                f"{LogTag.TOOL} retrieve_tools refused activated namespace not in user_namespaces",
                namespace=namespace,
            )
            continue
        log.info(f"{LogTag.TOOL} Adding search for activated namespace", namespace=namespace)
        search_ops.append(_search_op(namespace, query, limit))

    # Desktop-executed tools are only discoverable for desktop-app sessions
    # (include_desktop is derived from conversation_source upstream).
    if scope.include_desktop:
        log.info(f"{LogTag.TOOL} Adding search for desktop namespace")
        search_ops.append(_search_op(DESKTOP_TOOL_SPACE, query, 10))

    # Only MCP integrations index a pointer doc here; surfacing it is what
    # makes an unactivated MCP discoverable, so the model learns the id to
    # pass to activate_integration.
    if scope.include_subagents:
        log.info(f"{LogTag.TOOL} Adding search for subagents namespace")
        search_ops.append(_search_op(SUBAGENTS_NAMESPACE, query, 15))

    return search_ops


async def _run_searches(
    store: BaseStore, search_ops: list[SearchOp], query: str, scope: _RetrievalScope
) -> list[SearchTaskResult | BaseException]:
    """Run the store searches as one batch, so the query embeds once, beside the public search.

    A failed batch comes back as one exception in place of the store hit lists.
    """
    public = [search_public_integrations(query=query, limit=15)] if scope.include_subagents else []
    store_hits, *answers = await asyncio.gather(
        store.abatch(search_ops), *public, return_exceptions=True
    )
    public_hits = cast(list[SearchTaskResult | BaseException], answers)  # ty: ignore[disjoint-cast]  # gather types every answer as the union of all of them
    if isinstance(store_hits, BaseException):
        return [store_hits, *public_hits]
    return [*cast(list[SearchTaskResult], store_hits), *public_hits]  # ty: ignore[disjoint-cast]  # a batch of only searches answers only with hits


def _process_public_integration_result(
    result: list[PublicIntegrationSearchHit],
) -> list[ScoredToolHit]:
    """Process public integration search results.

    These are integrations the user has NOT connected: they render as
    ``integration:<id> (Name)`` entries, so the model can activate them
    directly, which is also what renders the connect card.
    """
    processed: list[ScoredToolHit] = []
    for item in result:
        integration_id = item.integration_id
        if integration_id:
            name = item.name
            key = (
                f"{_INTEGRATION_PREFIX}{integration_id} ({name})"
                if name
                else f"{_INTEGRATION_PREFIX}{integration_id}"
            )
            processed.append(ScoredToolHit(id=key, score=item.relevance_score))
    return processed


def _mcp_pointer_hit(item: SearchItem, connected_integration_ids: set[str]) -> ScoredToolHit | None:
    """The mcp_integration: entry for a subagents-namespace pointer, or None for a stale doc.

    Pointers exist only for MCP integrations, static (source "mcp", the default
    for docs predating the field) or custom; anything else predates the index.
    The namespace is shared by every user, so a custom pointer surfaces only to
    a user connected to that very integration.
    """
    # value is unpickled from the store: the dict annotation is a claim, not a check.
    raw_value: object = item.value
    if not isinstance(raw_value, dict):
        return None
    value: _SubagentPointerValue = cast(_SubagentPointerValue, raw_value)
    source = value.get("source", "mcp")
    if source not in ("custom", "mcp"):
        return None
    integration_id = str(item.key).removeprefix(_STATIC_POINTER_KEY_PREFIX)
    if source == "custom" and integration_id not in connected_integration_ids:
        return None
    name = value.get("name")
    entry = (
        f"{_MCP_INTEGRATION_PREFIX}{integration_id} ({name})"
        if name
        else f"{_MCP_INTEGRATION_PREFIX}{integration_id}"
    )
    return ScoredToolHit(id=entry, score=item.score)


def _is_delegated_elsewhere(
    item: SearchItem, tool_registry: ToolRegistry, active_namespaces: set[str] | None
) -> bool:
    """Whether a hit's tool runs only in its owner's context.

    Namespaces activated in-conversation via activate_integration are exempt:
    the activation reply promises their long tail is retrievable.
    """
    # Tool namespaces are single-segment: the catalog stores (namespace,).
    namespace_key = "::".join(item.namespace)  # pragma: no mutate — 1-tuple, no separator
    if namespace_key in (active_namespaces or ()):
        return False
    tool_category_name = tool_registry.get_category_of_tool(str(item.key))
    if not tool_category_name:
        return False
    category = tool_registry.get_category(name=tool_category_name)
    return bool(category and category.is_delegated)


def _process_catalog_search_result(
    result: list[SearchItem],
    available_tool_names: set[str],
    tool_registry: ToolRegistry,
    hit_filter: _HitFilter,
) -> list[ScoredToolHit]:
    """Process catalog store search results."""
    processed: list[ScoredToolHit] = []

    for item in result:
        tool_key = str(item.key)
        namespace = item.namespace if hasattr(item, "namespace") else None

        if namespace == (SUBAGENTS_NAMESPACE,):
            if (
                hit_filter.include_subagents
                and (hit := _mcp_pointer_hit(item, hit_filter.connected_integration_ids))
                is not None
            ):
                processed.append(hit)
            continue

        # Subagents see only the webpage tools of the general namespace.
        if (
            namespace == ("general",)
            and hit_filter.tool_space != "general"
            and tool_key not in WEBPAGE_TOOLS
        ):
            continue

        if hit_filter.include_subagents and _is_delegated_elsewhere(
            item, tool_registry, hit_filter.active_namespaces
        ):
            continue

        # Tool namespaces are single-segment: the catalog stores (namespace,).
        namespace_key = "::".join(namespace or ())  # pragma: no mutate — 1-tuple, no separator
        tool_name = hit_filter.mcp_live_names.get(namespace_key, {}).get(tool_key, tool_key)
        if tool_name in available_tool_names:
            processed.append(ScoredToolHit(id=tool_name, score=item.score))

    return processed


def _process_search_results(
    results: list[SearchTaskResult | BaseException],
    available_tool_names: set[str],
    tool_registry: ToolRegistry,
    hit_filter: _HitFilter,
) -> list[ScoredToolHit]:
    """Process all search results and return unified list."""
    all_results: list[ScoredToolHit] = []

    for idx, result in enumerate(results):
        if isinstance(result, BaseException):
            # Already logged (with type) at the gather site in retrieve_tools.
            continue

        if not result:
            continue

        if isinstance(result[0], PublicIntegrationSearchHit):
            processed = _process_public_integration_result(
                cast(list[PublicIntegrationSearchHit], result)
            )
        else:
            items = cast(list[SearchItem], result)
            try:
                preview = [
                    {
                        "key": str(item.key),
                        "namespace": item.namespace if hasattr(item, "namespace") else None,
                        "score": item.score,
                    }
                    for item in items[:20]
                ]
                log.debug(
                    f"{LogTag.TOOL} Catalog search raw hits",
                    task_index=idx,
                    tool_space=hit_filter.tool_space,
                    hit_count=len(result),
                    preview=preview,
                )
            except Exception as e:
                log.debug(
                    f"{LogTag.TOOL} Catalog search raw hits log failed",
                    task_index=idx,
                    error_type=type(e).__name__,
                )
            processed = _process_catalog_search_result(
                items, available_tool_names, tool_registry, hit_filter
            )

        all_results.extend(processed)

    return all_results


def _deduplicate_and_sort(
    results: list[ScoredToolHit],
    limit: int,
) -> list[str]:
    """Remove duplicates, sort by score, and return top results."""
    seen: set[str] = set()
    unique_results: list[ScoredToolHit] = []

    for r in results:
        if r["id"] not in seen:
            seen.add(r["id"])
            unique_results.append(r)
    unique_results.sort(key=_hit_score, reverse=True)
    top: list[ScoredToolHit] = unique_results[:limit]
    return [str(r["id"]) for r in top]


def _hit_score(hit: ScoredToolHit) -> float:
    return hit["score"] or 0.0


def _split_prefixed_entry(entry: str, prefix: str) -> tuple[str, str | None]:
    """``<prefix><id> (Name)`` -> (id, name)."""
    tail = entry[len(prefix) :]
    if " (" in tail and tail.endswith(")"):
        entry_id, name = tail.split(" (", 1)
        return entry_id, name[:-1]
    return tail, None


def _pointer_integration_id(name: str) -> str | None:
    """The integration id of a discovery pointer (or a legacy ``subagent:`` one), else None."""
    for prefix in (*_POINTER_PREFIXES, _STATIC_POINTER_KEY_PREFIX):
        if name.startswith(prefix):
            entry_id, _ = _split_prefixed_entry(name, prefix)
            # Legacy pointers wrapped the static "subagent:<id>" store key once more.
            return entry_id.removeprefix(_STATIC_POINTER_KEY_PREFIX)
    return None


async def _load_best_matches(
    scope: _RetrievalScope,
    tool_registry: ToolRegistry,
    hits: Sequence[str],
    bindable: AbstractSet[str],
    mcp_tool_names: set[str],
) -> _LoadedMatches:
    """Load the top matches whose schemas fit SEARCH_LOADS_MAX_CHARS, passing over one that does not."""
    best = [name for name in hits if _pointer_integration_id(name) is None]
    bound: list[str] = []
    docs: dict[str, str] = {}
    room = SEARCH_LOADS_MAX_CHARS
    for name in best[:SEARCH_LOADS_MAX_TOOLS]:
        proxied = _is_execute_routed(tool_registry, name, mcp_tool_names)
        meta = tool_registry.get_tool_meta(name)
        if proxied:
            rendered = await _render_proxied_docs(scope.user_id, [name])
            schema = rendered[0] if rendered else None
        elif meta is not None and name in bindable:
            schema = json.dumps(convert_to_openai_tool(meta.tool))
        else:
            schema = None
        if schema is None or len(schema) > room:
            continue
        room -= len(schema)
        if proxied:
            docs[name] = schema
        else:
            bound.append(name)
    return _LoadedMatches(bound, docs)


def _connected_inactive_named_in(
    query: str | None,
    connected_integrations: Mapping[str, str | None],
    active_namespaces: AbstractSet[str],
) -> list[tuple[str, str]]:
    """Connected provider integrations named in query whose tool space is not active yet."""
    if not query or not connected_integrations:
        return []
    matches: list[tuple[str, str]] = []
    for provider in providers_named_in(query):
        if provider.id not in connected_integrations:
            continue
        if provider.config.tool_space and provider.config.tool_space in active_namespaces:
            continue
        matches.append((provider.id, connected_integrations[provider.id] or provider.name))
    return matches


def _discovery_next_step(
    total_candidates: int,
    not_connected_lines: list[str],
    *,
    loaded: _LoadedMatches,
    has_mcp_integrations: bool,
    has_new_integrations: bool,
    connected_to_activate: Sequence[tuple[str, str]] = (),
) -> dict[str, object]:
    """The payload's next instruction, plus the nothing-matched flag when it applies."""
    activate_lines = [
        f'{name} is connected but not active yet: call activate_integration(integration_id="{iid}") '
        "to load its tools and schemas."
        for iid, name in connected_to_activate
    ]
    if total_candidates == 0 and (not_connected_lines or activate_lines):
        # Nothing else matched: activation or missing connection is the whole answer.
        return {"next": " ".join([*activate_lines, *not_connected_lines])}
    if total_candidates == 0:
        return {
            "search_matched_nothing": True,
            "next": (
                "The search matched NOTHING. Retry ONCE with a broader query "
                "naming the action ('send email', not a product name). If you "
                "already know the exact tool name, skip search and call "
                "retrieve_tools(exact_tool_names=[...]). Otherwise tell the "
                "user the capability is unavailable. Never repeat the same query."
            ),
        }
    steps: list[str] = []
    if loaded.bound:
        steps.append(f"Loaded, call directly by name now: {', '.join(loaded.bound)}.")
    if loaded.docs:
        steps.append(f"Loaded, run via execute with the schemas below: {', '.join(loaded.docs)}.")
    steps.append(
        f"Load {'any other listed ' if steps else ''}with "
        "retrieve_tools(exact_tool_names=[...]): internal tools bind "
        "and are called by name, integration tools (ALLCAPS) return schemas to "
        "run via execute and are never bound. Act on integrations yourself."
    )
    if has_mcp_integrations:
        steps.append(
            "mcp_integrations are MCP integrations whose tools are not loaded yet: "
            'call activate_integration(integration_id="<id>") to load one, then run '
            "its tools yourself via execute."
        )
    if has_new_integrations:
        steps.append(
            "new_integrations are not connected yet: call "
            "activate_integration(id) anyway — that call is what shows the user "
            "the connect card."
        )
    return {"next": " ".join([*activate_lines, *not_connected_lines, *steps])}


def _render_discovery_response(
    hits: _RankedHits,
    tool_registry: ToolRegistry,
    connected_integrations: dict[str, str | None],
    query: str | None,
    not_connected: Sequence[_UnconnectedIntegration],
    background: bool,
) -> str:
    """Render discovery hits as the JSON the model acts on, then the docs of the tools it loaded.

    Only real tools are listed, plus pointer kinds the model passes to
    activate_integration: mcp_integration (MCP integrations, whose tools
    live in namespaces discovery enters only once activated), connected
    inactive provider integrations named in the query, and integration
    (not-yet-connected integrations; activating one renders its connect card).
    """
    connected_to_activate = hits.connected_to_activate
    bindable: list[str] = []
    mcp: list[tuple[str, str | None]] = []
    new: list[tuple[str, str | None]] = []
    for entry in hits.tools:
        if entry.startswith(_MCP_INTEGRATION_PREFIX):
            mcp.append(_split_prefixed_entry(entry, _MCP_INTEGRATION_PREFIX))
        elif entry.startswith(_INTEGRATION_PREFIX):
            new.append(_split_prefixed_entry(entry, _INTEGRATION_PREFIX))
        else:
            bindable.append(entry)

    def _tool_entry(name: str) -> _DiscoveredTool:
        category = tool_registry.get_category_of_tool(name)
        meta = tool_registry.get_tool_meta(name)
        entry: _DiscoveredTool = {
            "name": name,
            "source": connected_integrations.get(category) or category
            if category in connected_integrations
            else "gaia",
        }
        if meta and meta.destructive:
            entry["needs_approval"] = True
        return entry

    def _id_entry(pair: tuple[str, str | None]) -> dict[str, str]:
        sid, name = pair
        return {"id": sid, "name": name} if name else {"id": sid}

    payload: dict[str, object] = {
        "tools_to_bind": [_tool_entry(n) for n in bindable],
        "mcp_integrations": [_id_entry(p) for p in mcp],
        "new_integrations": [_id_entry(p) for p in new],
    }
    if connected_to_activate:
        payload["connected_integrations_to_activate"] = [
            {"id": iid, "name": name} for iid, name in connected_to_activate
        ]
    if hits.total_candidates > hits.limit:
        payload["truncated"] = {"shown": len(hits.tools), "total": hits.total_candidates}
    if not_connected:
        payload["not_connected"] = [
            {"id": integration.id, "name": integration.name} for integration in not_connected
        ]
    payload.update(
        _discovery_next_step(
            hits.total_candidates,
            [_not_connected_line(integration, background) for integration in not_connected],
            loaded=hits.loaded,
            has_mcp_integrations=bool(mcp),
            has_new_integrations=bool(new),
            connected_to_activate=connected_to_activate,
        )
    )
    if query:
        payload["query"] = query
    return "\n\n".join([json.dumps(payload, indent=2), *hits.loaded.docs.values()])


_NO_USABLE_ARGUMENT_HINT = (
    "retrieve_tools received no usable argument (an empty "
    "exact_tool_names counts as none). Next step: pass "
    "query='what you want to do' to discover, or "
    "exact_tool_names=['TOOL_NAME'] to bind a known tool."
)


def _triage_exact_names(
    exact_tool_names: list[str],
    tool_registry: ToolRegistry,
    bindable_set: AbstractSet[str],
    global_tool_names: set[str],
    mcp_tool_names: set[str],
    include_desktop: bool,
) -> _BindingTriage:
    """Sort requested names into bindable (canonicalised), unknown and out-of-scope."""
    known_by_canonical = canonical_tool_name_map(bindable_set | mcp_tool_names)
    triage = _BindingTriage()
    for tool_name in exact_tool_names:
        if (integration_id := _pointer_integration_id(tool_name)) is not None:
            # A discovery pointer names an integration, never a tool: it loads
            # through activate_integration, so it is neither bound nor unknown.
            triage.pointers.append(integration_id)
        elif (
            not include_desktop
            and tool_registry.get_category_of_tool(tool_name) == DESKTOP_TOOL_CATEGORY
        ):
            # Desktop tools must not bind outside desktop sessions —
            # the tools also re-check the source at execution time.
            triage.unknown.append(tool_name)
        elif tool_name in bindable_set or tool_name in mcp_tool_names:
            triage.validated.append(tool_name)
        elif canonical := known_by_canonical.get(tool_name.replace("-", "_")):
            triage.validated.append(canonical)
            if canonical != tool_name:
                triage.renamed[tool_name] = canonical
        elif tool_name in global_tool_names:
            # Known globally, but not in this agent's scope.
            triage.out_of_scope.append(tool_name)
        else:
            triage.unknown.append(tool_name)
    return triage


def _binding_guidance(
    out_of_scope_tool_names: list[str],
    unconnected: dict[str, _UnconnectedIntegration],
    background: bool,
    pointers: Sequence[str] = (),
) -> list[str]:
    """The lines telling the model which requested tools cannot run here, and why."""
    guidance: list[str] = [
        f"{integration_id} is an integration, not a tool, so nothing was bound for it: "
        f'call activate_integration(integration_id="{integration_id}") to load its tools.'
        for integration_id in dict.fromkeys(pointers)
    ]
    if out_of_scope_tool_names:
        guidance.append(
            "These tools are not available inside this subagent and cannot be "
            f"bound here: {', '.join(out_of_scope_tool_names)}. They belong to the "
            "main executor, not this subagent. Do not retry binding them; finish "
            "your task here and let the executor handle them."
        )
    tools_by_integration: dict[_UnconnectedIntegration, list[str]] = {}
    for name, integration in unconnected.items():
        tools_by_integration.setdefault(integration, []).append(name)
    guidance.extend(
        _not_connected_line(integration, background, names)
        for integration, names in tools_by_integration.items()
    )
    return guidance


def _render_binding_response(
    bound_tool_names: list[str],
    proxied_docs: list[str],
    renamed_tools: dict[str, str],
    unknown_tool_names: list[str],
    guidance: list[str],
) -> str:
    """Render a binding-mode result as the text the model acts on."""
    bind_lines: list[str] = []
    if bound_tool_names:
        bind_lines.append(f"Bound {len(bound_tool_names)} tools, call them directly:")
        bind_lines.extend(f"  - {name}" for name in bound_tool_names)
        if any(name in TRACKED_TODO_TOOL_NAMES for name in bound_tool_names):
            bind_lines.append("")
            bind_lines.append(TODO_SYSTEM_PROMPT)
    if proxied_docs:
        bind_lines.append(
            f"{len(proxied_docs)} integration tool(s) ready to run via execute. "
            f"{_EXECUTE_DOCS_INSTRUCTION}"
        )
        bind_lines.extend(proxied_docs)
    if renamed_tools:
        bind_lines.append(
            "Resolved to their canonical names, use these from now on: "
            + ", ".join(f"{req} -> {canon}" for req, canon in renamed_tools.items())
        )
    if unknown_tool_names:
        bind_lines.append(
            f"Not found, nothing bound: {', '.join(unknown_tool_names)}. "
            "Do not retry these names; run retrieve_tools(query=...) to find "
            "what actually exists."
        )
    bind_lines.extend(guidance)
    return "\n".join(bind_lines)


async def _rescue_catalog_slugs(user_id: str, unknown: list[str]) -> tuple[list[str], list[str]]:
    """Split unknown names into catalog slugs the resolver can run and names that stay unknown.

    Catalog slugs never materialize locally, so the registry alone would report
    a capability the catalog has as unknown.
    """
    rescued: list[str] = []
    still_unknown: list[str] = []
    for name in unknown:
        if is_catalog_slug(name) and await find_tool(user_id, name):
            rescued.append(name)
        else:
            still_unknown.append(name)
    return rescued, still_unknown


def _split_proxied(
    tool_registry: ToolRegistry,
    names: list[str],
    bindable_set: AbstractSet[str],
    mcp_tool_names: set[str],
) -> tuple[list[str], list[str]]:
    """Split validated names into execute-proxied integration tools and bindable internal tools.

    Integration tools (Composio + MCP) are never bound: binding mode returns
    their schema docs and they run through the execute proxy.
    """
    proxied: list[str] = []
    bound: list[str] = []
    for name in names:
        if _is_execute_routed(tool_registry, name, mcp_tool_names) or (
            name not in bindable_set and is_catalog_slug(name)
        ):
            proxied.append(name)
        else:
            bound.append(name)
    return proxied, bound


async def _bind_exact_tools(
    scope: _RetrievalScope,
    tool_registry: ToolRegistry,
    global_tool_names: set[str],
    exact_tool_names: list[str],
) -> RetrieveToolsResult:
    """Binding mode: bind internal tools, return schema docs for integration tools."""
    # Validate against the agent's scoped set, not the global registry —
    # else an out-of-scope tool reports a fake bind the graph then rejects,
    # looping the model bind->reject.
    bindable_set = scope.bindable if scope.bindable is not None else global_tool_names
    mcp_tool_names_set = (
        await _user_mcp_tools(
            scope.user_id, await _active_integration_targets(scope.conversation_id)
        )
    ).names
    triage = _triage_exact_names(
        exact_tool_names,
        tool_registry,
        bindable_set,
        global_tool_names,
        mcp_tool_names_set,
        scope.include_desktop,
    )

    # An unconnected integration's tools cannot run, so they are neither
    # rescued nor documented: one line says so and names the next step.
    # Per-user MCP tools exist only while connected, so never need this.
    unconnected = await _unconnected_for_tools(
        scope.user_id,
        [name for name in [*triage.validated, *triage.unknown] if name not in mcp_tool_names_set],
    )
    validated_tool_names = [n for n in triage.validated if n not in unconnected]

    rescued, unknown_tool_names = await _rescue_catalog_slugs(
        scope.user_id, [n for n in triage.unknown if n not in unconnected]
    )
    validated_tool_names.extend(rescued)

    proxied_names, bound_tool_names = _split_proxied(
        tool_registry, validated_tool_names, bindable_set, mcp_tool_names_set
    )
    proxied_docs = await _render_proxied_docs(scope.user_id, proxied_names)

    if unknown_tool_names:
        # Surfacing this is important: silently dropping requested tools
        # makes registry-population bugs invisible to operators.
        log.warning(
            f"{LogTag.TOOL} retrieve_tools binding dropped unknown tools",
            tool_space=scope.tool_space,
            unknown=unknown_tool_names,
            available_count=len(bindable_set),
        )
    if triage.out_of_scope:
        log.warning(
            "retrieve_tools binding rejected out-of-scope tools",
            tool_space=scope.tool_space,
            out_of_scope=triage.out_of_scope,
        )

    log.set(
        tool_retrieval={
            "mode": "binding",
            "tools_requested": len(exact_tool_names),
            "tools_bound": len(bound_tool_names),
            "tools_proxied": len(proxied_names),
            "tools_filtered": len(exact_tool_names) - len(bound_tool_names) - len(proxied_names),
            "tools_not_connected": len(unconnected),
        }
    )

    # Bind valid tools regardless; out-of-scope guidance stays in its own
    # list, since a name-vs-sentence filter re-emitted every proxied name
    # as NOT callable by name.
    guidance = _binding_guidance(
        triage.out_of_scope, unconnected, scope.background, triage.pointers
    )
    return RetrieveToolsResult(
        tools_to_bind=bound_tool_names,
        response=[*bound_tool_names, *proxied_names, *guidance],
        response_text=_render_binding_response(
            bound_tool_names, proxied_docs, triage.renamed, unknown_tool_names, guidance
        ),
    )


def _raise_if_every_search_failed(results: list[SearchTaskResult | BaseException]) -> None:
    """Log each failed search task; raise when none answered.

    A partial outage degrades to the namespaces that answered, but a total
    outage must raise so the retry policy sees a failure, not silent emptiness.
    """
    failures = [r for r in results if isinstance(r, BaseException)]
    for failure in failures:
        log.error(
            f"{LogTag.TOOL} retrieve_tools search task failed",
            error=str(failure),
            error_type=type(failure).__name__,
        )
    if failures and len(failures) == len(results):
        raise failures[0]


def _catalog_hit_lists(results: list[SearchTaskResult | BaseException]) -> list[list[SearchItem]]:
    """The non-empty store hit lists, leaving out the public-integration ones."""
    return [
        cast(list[SearchItem], result)
        for result in results
        if isinstance(result, list)
        and result
        and not isinstance(result[0], PublicIntegrationSearchHit)
    ]


def _search_hit_stats(results: list[SearchTaskResult | BaseException]) -> _SearchHitStats:
    """Count raw catalog and public-integration hits, per namespace, plus a short preview."""
    public_hits = sum(
        len(result)
        for result in results
        if isinstance(result, list) and result and isinstance(result[0], PublicIntegrationSearchHit)
    )
    catalog_items = [item for hits in _catalog_hit_lists(results) for item in hits]
    per_namespace_hits = Counter(
        "::".join(item.namespace) if item.namespace else "default" for item in catalog_items
    )
    catalog_preview = [
        f"{item.namespace}::{item.key}" for item in catalog_items[:_CATALOG_PREVIEW_SIZE]
    ]
    return _SearchHitStats(
        len(catalog_items), public_hits, dict(per_namespace_hits), catalog_preview
    )


async def _discover_tools(
    store: BaseStore,
    query: str,
    scope: _RetrievalScope,
    tool_registry: ToolRegistry,
    global_tool_names: set[str],
    limit: int,
) -> RetrieveToolsResult:
    """Discovery mode: semantic search across every tool space the call may reach, its best matches loaded."""
    user_id = scope.user_id
    tool_space = scope.tool_space
    # Get user context (namespaces + connected integrations for labels)
    (user_namespaces, connected_integrations) = await _get_user_context(
        user_id, tool_space, scope.include_subagents
    )

    # Build and run the searches
    active_targets = await _active_integration_targets(scope.conversation_id)
    active_namespaces = await _active_tool_spaces(active_targets)
    search_ops = _build_search_ops(query, scope, user_namespaces, limit, active_namespaces)

    results = await _run_searches(store, search_ops, query, scope)
    _raise_if_every_search_failed(results)

    # MCP tool names don't live in the global registry anymore (resilience
    # rewrite removed the per-user categories) — union with the live MCPClient
    # names so the discovery filter doesn't drop every PostHog/Notion/etc. hit.
    user_mcp_tools = await _user_mcp_tools(user_id, active_targets)
    available_tool_names_set = global_tool_names | user_mcp_tools.names

    stats = _search_hit_stats(results)

    all_results = _process_search_results(
        results,
        available_tool_names_set,
        tool_registry,
        _HitFilter(
            include_subagents=scope.include_subagents,
            connected_integration_ids=set(connected_integrations),
            tool_space=tool_space,
            active_namespaces=active_namespaces,
            mcp_live_names=user_mcp_tools.live_by_index_key,
        ),
    )

    final_tools = _deduplicate_and_sort(all_results, limit)
    # A scoped worker searches its own, connected space; only the main
    # context can be asked about an integration it has not connected or activated.
    not_connected = await _unconnected_named_in(user_id, query) if scope.include_subagents else []
    connected_to_activate = (
        _connected_inactive_named_in(query, connected_integrations, active_namespaces)
        if scope.include_subagents
        else []
    )
    loaded = await _load_best_matches(
        scope,
        tool_registry,
        final_tools,
        scope.bindable if scope.bindable is not None else global_tool_names,
        user_mcp_tools.names,
    )

    retrieval_event: dict[str, object] = {
        "mode": "discovery",
        "query": user_text_shape(query),
        "tool_space": tool_space,
        "user_id": user_id,
        "namespaces_searched": sorted(user_namespaces),
        "active_namespaces": sorted(active_namespaces),
        "tools_discovered": len(final_tools),
        "tools_bound": len(loaded.bound),
        "tools_proxied": len(loaded.docs),
        "catalog_hits": stats.catalog_hits,
        "public_hits": stats.public_hits,
        "per_namespace_hits": stats.per_namespace_hits,
        "candidates_after_filter": len(all_results),
        "catalog_preview": stats.catalog_preview,
        "not_connected": [integration.id for integration in not_connected],
    }
    if connected_to_activate:
        retrieval_event["connected_to_activate"] = [iid for iid, _ in connected_to_activate]
    log.set(tool_retrieval=retrieval_event)
    if stats.catalog_hits == 0:
        log.warning(
            f"{LogTag.TOOL} retrieve_tools: 0 catalog hits — check that index_tools_to_store actually wrote docs for this namespace",
            tool_space=tool_space,
            user_id=user_id,
        )

    return RetrieveToolsResult(
        tools_to_bind=list(loaded.bound),
        response=final_tools,
        response_text=_render_discovery_response(
            _RankedHits(final_tools, len(all_results), limit, loaded, connected_to_activate),
            tool_registry,
            connected_integrations,
            query,
            not_connected,
            scope.background,
        ),
    )


def get_retrieve_tools_function(
    tool_space: str = "general",
    include_subagents: bool = True,
    limit: int = 25,
    bindable_tool_names: AbstractSet[str] | None = None,
) -> Callable[..., Awaitable[RetrieveToolsResult]]:
    """Get a retrieve_tools function configured for specific context.

    The ``...`` in the return type is deliberate (Type Safety items 11/14): the
    result is handed to ``create_agent(retrieve_tools_coroutine=...)``, which
    wraps it in a ``StructuredTool``. LangGraph then calls it by keyword with
    ``store``/``config`` injected and the rest supplied by the model, so pinning
    a parameter list here would describe a call shape that never happens.

    This unified function handles both tool discovery (semantic search) and tool binding.
    - When `query` is provided: Loads the best matches and names the rest
    - When `exact_tool_names` is provided: Binds and returns validated tool names

    Args:
        tool_space: Namespace to search for tools
        include_subagents: Scoped-agent toggle. False (a scoped worker
            searching its own space) skips the connected-integrations lookup
            and the delegated-tool filter, so it sees its own toolkit.
        limit: Maximum number of tool results for semantic search
        bindable_tool_names: The set of tool names this agent's graph can actually
            bind and execute. When set (scoped agents like MCP workers),
            binding validates against it instead of the global registry, so a tool
            the graph can't execute is never reported as a successful bind. None ->
            validate against the global registry (main executor/comms carry it).

    Returns:
        Configured retrieve_tools coroutine that returns RetrieveToolsResult
    """

    async def retrieve_tools(
        store: Annotated[BaseStore, InjectedStore],
        config: RunnableConfig,
        query: str | None = None,
        # Non-nullable on purpose: a `list[str] | None` emits an anyOf JSON schema
        # that MiniMax M3 can't populate — it sends exact_tool_names: [] regardless
        # of how many names it means to bind. A plain array schema fixes it.
        exact_tool_names: list[str] = Field(default_factory=list),
    ) -> RetrieveToolsResult:
        configurable: AgentConfigurable = agent_configurable(config)
        user_id = get_user_id(config)
        # Later readers of the live bag see the user even when only metadata named it.
        # Indexed, not via agent_configurable: an empty bag reads back as a throwaway copy.
        config["configurable"]["user_id"] = user_id
        log.info(
            f"{LogTag.TOOL} retrieve_tools called",
            query=user_text_shape(query) if query else None,
            exact_tool_names=exact_tool_names,
            tool_space=tool_space,
            include_subagents=include_subagents,
            user_id=user_id,
        )
        tool_registry = await get_tool_registry()
        global_tool_names = set(tool_registry.get_tool_names())
        log.info(
            f"{LogTag.TOOL} Registry available tools",
            available_tool_count=len(global_tool_names),
        )

        # Desktop tools only surface for desktop-app conversations, and only
        # in the main agent context (subagents keep their own tool space).
        conversation_source = ConversationSource.coerce(configurable.get("conversation_source"))
        scope = _RetrievalScope(
            user_id=user_id,
            tool_space=tool_space,
            include_subagents=include_subagents,
            include_desktop=(
                conversation_source is ConversationSource.DESKTOP and tool_space == "general"
            ),
            # No user is present to connect anything, so an unconnected integration is reported.
            background=configurable.get("execution_mode") == "background",
            conversation_id=configurable.get("conversation_id"),
            bindable=bindable_tool_names,
        )

        if exact_tool_names:
            return await _bind_exact_tools(
                scope, tool_registry, global_tool_names, exact_tool_names
            )
        if query:
            return await _discover_tools(
                store, query, scope, tool_registry, global_tool_names, limit
            )
        # A no-usable-argument call (e.g. exact_tool_names=[]) must NOT crash
        # the run — that aborts the whole turn over a recoverable model slip.
        # Return a corrective hint so the caller self-corrects next step.
        return RetrieveToolsResult(tools_to_bind=[], response=[_NO_USABLE_ARGUMENT_HINT])

    # The LLM-facing docstring is a static constant.
    retrieve_tools.__doc__ = _RETRIEVE_TOOLS_BASE_DOC

    return retrieve_tools


async def search_exposed_tools(
    user_id: str, query: str, limit: int = EXPOSED_TOOL_SEARCH_LIMIT
) -> list[ExposedTool]:
    """Rank the tools an outside app may call for a query, from every space the user can use.

    Unlike retrieve_tools, delegated spaces (todos, connected toolkits) are searched
    directly: an outside app has no conversation to activate them in. Each space is searched
    past the tools it withholds, so they never crowd out the ones exposure_refusal admits.
    """
    tool_registry = await get_tool_registry()
    user_namespaces = (await get_user_available_tool_namespaces(user_id)).namespaces
    categories = tool_registry.get_all_category_objects().values()
    exposed_spaces = {category.space for category in categories if category.external_tools}
    withheld = Counter(
        category.space
        for category in categories
        for tool in category.tools
        if not category.exposes(tool.name)
    )
    namespaces = sorted((user_namespaces | exposed_spaces) - {SUBAGENTS_NAMESPACE})
    store = await get_catalog_store()
    hit_lists = cast(  # ty: ignore[disjoint-cast]  # a batch of only searches answers only with hits
        list[list[SearchItem]],
        await store.abatch(
            [_search_op(namespace, query, limit + withheld[namespace]) for namespace in namespaces]
        ),
    )
    hits = [
        ScoredToolHit(id=str(item.key), score=item.score) for items in hit_lists for item in items
    ]
    ranked = _deduplicate_and_sort(hits, len(hits))  # pragma: no mutate -- None keeps all
    listed = await asyncio.gather(*(_exposed_tool(user_id, name) for name in ranked))
    return [tool for tool in listed if tool is not None][:limit]


async def _exposed_tool(user_id: str, name: str) -> ExposedTool | None:
    resolved = await resolve_tool(user_id, name)
    if resolved is None or await exposure_refusal(user_id, resolved) is not None:
        return None
    first_line = resolved.tool.description.strip().partition("\n")[0]
    return ExposedTool(
        name=resolved.name,
        description=textwrap.shorten(first_line, EXPOSED_TOOL_DESCRIPTION_MAX_CHARS),
        effect=await tool_effect(resolved),
    )
