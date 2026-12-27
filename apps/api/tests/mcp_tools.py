"""MCP tools as a live connection holds them: annotated by the server, stamped with its identity."""

from langchain_core.tools import BaseTool

from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from app.services.mcp.tool_naming import stamp_tool_metadata
from tests.factories import make_tool


def make_mcp_tool(name: str, annotations: dict[str, bool] | None = None) -> BaseTool:
    """Build a connected server's tool; it declares itself read-only unless annotations say otherwise."""
    declared = {"readOnlyHint": True} if annotations is None else annotations
    tool = make_tool(name, metadata={MCP_ANNOTATIONS_METADATA_KEY: declared})
    stamp_tool_metadata([tool], "int-1", "https://mcp.example.com/api", "Example")
    return tool
