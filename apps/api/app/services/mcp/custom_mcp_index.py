"""Index a connected custom MCP into the store's subagents namespace for discovery."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from langgraph.store.base import BaseStore, PutOp

from app.constants.catalog import SUBAGENTS_NAMESPACE
from app.constants.log_tags import LogTag
from shared.py.wide_events import log


class IndexedToolSummary(Protocol):
    """What the pointer description reads from a tool: a live BaseTool or its stored metadata."""

    @property
    def name(self) -> str: ...

    @property
    def description(self) -> str | None: ...


@dataclass(frozen=True)
class CustomMcpIndexRequest:
    """The custom-MCP identity/description cluster indexed for discovery.

    Args:
        integration_id: Unique ID of the custom integration (12-char hex)
        name: Display name of the integration
        description: Description of what the integration does
        tools: The MCP's tools — their names/summaries are embedded so the
            integration ranks for what it can actually do (e.g. a "get_meetings"
            tool surfaces on a "meetings" query) instead of generic boilerplate.
    """

    integration_id: str
    name: str
    description: str
    tools: Sequence[IndexedToolSummary] | None = None


async def index_custom_mcp_as_subagent(
    store: BaseStore,
    request: CustomMcpIndexRequest,
) -> None:
    """Index a custom MCP so semantic search finds it as soon as the user connects it."""
    integration_id = request.integration_id
    name = request.name
    description = request.description
    tools = request.tools

    parts = [f"{name}."]
    if description:
        parts.append(f"{description}.")
    if tools:
        summaries: list[str] = []
        for t in tools:
            first_line = (t.description or "").strip().splitlines()
            summary = first_line[0][:120] if first_line else ""
            summaries.append(f"{t.name}: {summary}" if summary else t.name)
        parts.append(f"Available tools: {'; '.join(summaries)}.")
    rich_description = " ".join(parts)

    put_op = PutOp(
        namespace=(SUBAGENTS_NAMESPACE,),
        key=integration_id,
        value={
            "id": integration_id,
            "name": name,
            "description": rich_description,
            "source": "custom",
        },
        index=["description"],
    )

    await store.abatch([put_op])
    log.info(
        f"{LogTag.AGENT} Indexed custom MCP as subagent",
        integration_name=name,
        integration_id=integration_id,
        tool_count=len(tools or []),
    )
