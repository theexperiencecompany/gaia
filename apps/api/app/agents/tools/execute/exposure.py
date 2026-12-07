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
from app.agents.tools.execute.resolver import ResolvedTool
from app.config.oauth_config import get_integration_by_tool_slug
from app.config.settings import settings
from app.models.connected_app import ConnectedAppAccess
from app.models.execute_models import DispatchError, DispatchErrorKind, ToolEffect
from app.services.hil.tool_key import mcp_tool_identity
from app.services.integrations.integration_status import get_all_integrations_status
from app.services.tools.tools_service import category_display_name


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
    # Found on a server the user connected, whatever toolkit its name looks like.
    if mcp_tool_identity(resolved.tool) is not None:
        return None
    integration = get_integration_by_tool_slug(name)
    if integration is None:
        return None
    if user_id is not None and (await get_all_integrations_status(user_id)).get(integration.id):
        return None
    return DispatchError(
        kind=DispatchErrorKind.NOT_CONNECTED,
        detail=f"{integration.name} is not connected to the user's GAIA.",
        hint=f"The user can connect it at {settings.FRONTEND_URL}/integrations, then call again.",
    )


def ticket_refusal(tool_name: str) -> DispatchError:
    """Refuse an outside app a ticket operation: approving one redeems a write the user never gave it."""
    return DispatchError(
        kind=DispatchErrorKind.NOT_EXPOSED,
        detail=f"'{tool_name}' is a GAIA conversation ticket, not a tool.",
        hint="Nothing was run. Approvals happen in GAIA itself, never from a connected app.",
    )


async def access_level_categories() -> dict[ConnectedAppAccess, list[str]]:
    """Name the categories of GAIA's own tools each access level lets an outside app use.

    read lists a category with an exposed tool declared READ; read_write, one exposing any
    tool. Integration toolkits are left out: which are registered depends on the process.
    """
    registry = await get_tool_registry()
    read: list[str] = []
    read_write: list[str] = []
    for category in registry.get_all_category_objects().values():
        if category.require_integration:
            continue
        exposed = [
            tool
            for tool in category.tools
            if category.exposes(tool.name) and not needs_graph_state(tool.tool)
        ]
        if not exposed:
            continue
        name = category_display_name(category.name)
        read_write.append(name)
        if any(tool.effect is ToolEffect.READ for tool in exposed):
            read.append(name)
    return {ConnectedAppAccess.READ: read, ConnectedAppAccess.READ_WRITE: read_write}
