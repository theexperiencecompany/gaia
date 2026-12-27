"""What each connected user adds in memory: an instance per tool, not a Pydantic class per tool."""

from unittest.mock import MagicMock

from mcp.types import Tool
import pytest

from app.services.mcp.langchain_adapter import McpTool
from app.services.mcp.resilient_adapter import ResilientLangChainAdapter

SEARCH = Tool(
    name="search",
    description="Search the workspace.",
    inputSchema={"type": "object", "properties": {"query": {"type": "string"}}},
)


@pytest.mark.unit
def test_two_users_share_the_class_the_arguments_and_the_schema() -> None:
    adapter = ResilientLangChainAdapter()
    connectors = [MagicMock(name="one user's session"), MagicMock(name="another's")]

    tools = [adapter._convert_tool(SEARCH, connector) for connector in connectors]

    assert [type(tool) for tool in tools] == [McpTool, McpTool]
    one, other = (tool for tool in tools if isinstance(tool, McpTool))
    assert one.args_schema is other.args_schema
    assert one.server_schema is other.server_schema is SEARCH.inputSchema
    assert [one.tool_connector, other.tool_connector] == connectors


@pytest.mark.unit
def test_renaming_one_users_tool_leaves_the_others_alone() -> None:
    adapter = ResilientLangChainAdapter()
    one, other = (adapter._convert_tool(SEARCH, MagicMock()) for _ in range(2))
    assert isinstance(one, McpTool)
    assert isinstance(other, McpTool)

    one.name = "crm_search"

    assert (one.mcp_name, other.name) == ("search", "search")


@pytest.mark.unit
@pytest.mark.parametrize(
    ("server_name", "server_description", "name", "description"),
    [
        ("search", "Search the workspace.", "search", "Search the workspace."),
        ("", None, "NO NAME", ""),
    ],
)
def test_a_tool_the_server_left_bare_still_has_a_name_and_a_description(
    server_name: str, server_description: str | None, name: str, description: str
) -> None:
    bare = Tool(name=server_name, description=server_description, inputSchema={"type": "object"})

    tool = ResilientLangChainAdapter()._convert_tool(bare, MagicMock())

    assert isinstance(tool, McpTool)
    assert (tool.name, tool.mcp_name, tool.description) == (name, server_name, description)
