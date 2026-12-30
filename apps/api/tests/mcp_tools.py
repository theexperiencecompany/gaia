"""MCP tools as a live connection holds them: annotated by the server, stamped with its identity."""

from langchain_core.tools import BaseTool

from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from app.services.mcp.tool_naming import named_copies, stamp_tool_metadata
from tests.factories import make_tool


def make_mcp_tool(
    name: str,
    annotations: dict[str, bool] | None = None,
    *,
    description: str = "Send an email.",
    integration_id: str = "int-1",
    renamed: str | None = None,
) -> BaseTool:
    """Build a connected server's tool; it declares itself read-only unless annotations say otherwise.

    renamed gives it the GAIA name a collision would, as the user's live copy.
    """
    declared = {"readOnlyHint": True} if annotations is None else annotations
    tool = make_tool(name, description, metadata={MCP_ANNOTATIONS_METADATA_KEY: declared})
    stamp_tool_metadata([tool], integration_id, "https://mcp.example.com/api", "Example")
    if renamed is None:
        return tool
    (copy,) = named_copies([tool], {name: renamed})
    return copy
