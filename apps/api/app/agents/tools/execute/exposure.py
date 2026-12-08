"""Which tools an outside app (Connected apps) may reach, and the refusal for one it may not.

A tool is exposed when its registry category declares it (CategoryOptions.external_tools)
or it is one of the user's own integration tools PROVIDER_TOOLKIT_EXPOSURE does not
withhold, never when it needs a live graph, and only once its integration is connected.
Dispatch, discovery and the schema read all ask exposure_refusal, so what an app can find
is exactly what it can run.
"""

from langchain_core.tools import BaseTool
from pydantic import BaseModel

from app.agents.tools.core.registry import get_tool_registry
from app.agents.tools.execute.resolver import ResolvedTool, resolve_tool
from app.agents.tools.execute.tool_info import ToolContract, tool_contract
from app.config.oauth_config import get_integration_by_tool_slug
from app.config.settings import settings
from app.constants.chat import ConversationSource
from app.constants.connected_apps import ASK_TURN_TOOLS, CONNECTED_INTEGRATIONS_CONSENT_PREFIX
from app.constants.log_tags import LogTag
from app.models.agent_models import AgentConfigurable
from app.models.connected_app import ConnectedAppAccess
from app.models.execute_models import DispatchError, DispatchErrorKind, ToolEffect
from app.services.integrations.integration_status import get_all_integrations_status
from app.services.integrations.user_integrations import ConnectedIntegration, name_integrations
from shared.py.wide_events import log


def needs_graph_state(tool: BaseTool) -> bool:
    """Whether the tool takes an argument only a graph run injects (a tool call id, graph state).

    The input schema holds every argument and the tool-call schema only those a caller
    supplies; anything in the first and not the second is injected. Off the graph,
    calling such a tool raises.
    """
    call_schema = tool.tool_call_schema
    input_schema = tool.get_input_schema()
    if not (
        isinstance(call_schema, type)
        and issubclass(call_schema, BaseModel)
        and issubclass(input_schema, BaseModel)
    ):
        return False
    return bool(set(input_schema.model_fields) - set(call_schema.model_fields))


def is_ask_turn(configurable: AgentConfigurable) -> bool:
    """Whether the run answers a connected app's ask_gaia: its message came in over MCP."""
    return configurable.get("conversation_source") == ConversationSource.MCP


async def ask_turn_refusal(user_id: str | None, tool_name: str) -> DispatchError | None:
    """Refuse a tool GAIA's agent may not run for a connected app's ask: one not exposed to apps."""
    if tool_name in ASK_TURN_TOOLS:
        return None
    resolved = await resolve_tool(user_id, tool_name)
    if resolved is not None and resolved.exposed:
        return None
    log.warning(f"{LogTag.TOOL} tool refused in a connected app's ask", tool_name=tool_name)
    return DispatchError(
        kind=DispatchErrorKind.NOT_EXPOSED,
        detail=f"'{tool_name}' is not open to a request a connected app sent GAIA.",
        hint=(
            "Nothing was run. Do not retry it. Tell the user this needs them in GAIA itself, "
            "and carry on with the rest of the request."
        ),
    )


async def exposure_refusal(user_id: str | None, resolved: ResolvedTool) -> DispatchError | None:
    """Refuse a tool an outside app may not call, or whose integration is not connected."""
    name = resolved.name
    if not resolved.exposed:
        return DispatchError(
            kind=DispatchErrorKind.NOT_EXPOSED,
            detail=f"'{name}' is part of GAIA's own assistant and is not open to connected apps.",
            hint=(
                "Nothing was run. Do not retry it. Find a tool that is open to you with "
                "search_tools, or ask the user to do this in GAIA."
            ),
        )
    if needs_graph_state(resolved.tool):
        return DispatchError(
            kind=DispatchErrorKind.NOT_EXPOSED,
            detail=f"'{name}' only runs inside a GAIA conversation.",
            hint=(
                "Nothing was run. Do not retry it. Find another tool with search_tools, "
                "or ask the user to do this in GAIA."
            ),
        )
    integration = get_integration_by_tool_slug(name)
    if integration is None:
        return None
    if user_id is not None and (await get_all_integrations_status(user_id)).get(integration.id):
        return None
    return DispatchError(
        kind=DispatchErrorKind.NOT_CONNECTED,
        detail=f"{integration.name} is not connected to the user's GAIA.",
        hint=(
            f"The user can connect it at {settings.FRONTEND_URL.rstrip('/')}/integrations, "
            "then call again."
        ),
    )


async def exposed_tool_contract(user_id: str, tool_name: str) -> ToolContract | DispatchError:
    """Return the contract of a tool an outside app may call, or why it may not."""
    resolved = await resolve_tool(user_id, tool_name)
    if resolved is None:
        return DispatchError(
            kind=DispatchErrorKind.UNKNOWN_TOOL,
            detail=f"Unknown tool '{tool_name}'.",
            hint="Use a name exactly as search_tools returned it.",
        )
    refusal = await exposure_refusal(user_id, resolved)
    if refusal is not None:
        return refusal
    return await tool_contract(resolved)


async def access_level_categories(user_id: str) -> dict[ConnectedAppAccess, list[str]]:
    """Name what each access level adds: GAIA's own tool categories, then the user's connected apps.

    read lists a category with an exposed READ tool (the app can see it); read_write, one
    with an exposed WRITE tool (the app can change it). Integration toolkits carry no
    consent label; their tools are exposed once connected, so both levels close with one
    entry naming the integrations exposure_refusal reads as connected.
    """
    registry = await get_tool_registry()
    can_see: list[str] = []
    can_change: list[str] = []
    for category in registry.get_all_category_objects().values():
        if category.consent_label is None:
            continue
        effects = {
            tool.effect
            for tool in category.tools
            if category.exposes(tool.name) and not needs_graph_state(tool.tool)
        }
        if ToolEffect.READ in effects:
            can_see.append(category.consent_label)
        if effects - {ToolEffect.READ}:
            can_change.append(category.consent_label)
    statuses = await get_all_integrations_status(user_id)
    connected: list[ConnectedIntegration] = await name_integrations(
        {iid for iid, ok in statuses.items() if ok}
    )
    if connected:
        names = ", ".join(integration["name"] for integration in connected)
        entry = f"{CONNECTED_INTEGRATIONS_CONSENT_PREFIX}{names}"
        can_see.append(entry)
        can_change.append(entry)
    return {ConnectedAppAccess.READ: can_see, ConnectedAppAccess.READ_WRITE: can_change}
