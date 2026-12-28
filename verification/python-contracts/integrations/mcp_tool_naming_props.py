"""One tool name never resolves to two of a user's MCP tools.

Rules: for two connected MCP servers whose tools may share a name with each other or with a name
GAIA reserves, (1) every tool of every server gets a GAIA name, (2) no GAIA name is held by two
tools of different servers, (3) no GAIA name is one GAIA reserves unless the server exposes that name
unprefixed and GAIA let it through (it never does: a reserved name is always prefixed).
Why: the agent calls a tool by name; a name held by two tools sends the call to the wrong server,
and a name GAIA reserves would shadow one of GAIA's own tools (services/mcp/tool_naming.py,
mcp_utils.py gaia_tool_names).
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "apps" / "api"))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.services.mcp.tool_naming_rules import ServerToolNames, gaia_names_by_integration

MAX_TOOLS = 2
#: The names tools are drawn from by index: the plain ones two servers may share, and the ones
#: that prefixing a shared name with a source's slug would produce, which another server may expose.
NAMES = ("x", "a_x", "b_x", "a_x_2")


def no_gaia_name_names_two_tools(alpha: list[int], beta: list[int], reserved: list[int]) -> None:
    """Check two servers' tools get distinct GAIA names, none of them a name GAIA reserves."""
    assert len(alpha) <= MAX_TOOLS
    assert len(beta) <= MAX_TOOLS
    assert len(reserved) <= MAX_TOOLS
    assert all(0 <= index < len(NAMES) for index in alpha + beta + reserved)
    alpha_tools, beta_tools = [NAMES[i] for i in alpha], [NAMES[i] for i in beta]
    reserved_names = {NAMES[i] for i in reserved}
    names = gaia_names_by_integration(
        {"a": ServerToolNames("A", alpha_tools), "b": ServerToolNames("B", beta_tools)},
        reserved_names,
    )
    for tools, own in ((alpha_tools, names["a"]), (beta_tools, names["b"])):
        assert set(own) == set(tools)
        assert not set(own.values()) & reserved_names
    assert not set(names["a"].values()) & set(names["b"].values())
