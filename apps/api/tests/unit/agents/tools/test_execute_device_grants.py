"""dispatch_tool refuses a device tool whose capability the user has not granted on that device."""

from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
import pytest

from app.agents.tools.execute.dispatch import dispatch_tool
from app.agents.tools.execute.resolver import ResolvedTool
from app.constants.mcp import (
    MCP_DEVICE_ID_METADATA_KEY,
    MCP_INTEGRATION_ID_METADATA_KEY,
    MCP_SERVER_NAME_METADATA_KEY,
)
from app.models.execute_models import DispatchErrorKind

pytestmark = pytest.mark.unit

MODULE = "app.agents.tools.execute.dispatch"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
CONFIG: RunnableConfig = {"configurable": {"user_id": USER_ID}}
GRANTS_TABLE = "app.services.device.grants.list_grants_for_devices"


def _device_tool(server_name: str = "sms_read", device_id: str = "dev-1") -> StructuredTool:
    async def _run() -> str:
        return "messages"

    return StructuredTool.from_function(
        coroutine=_run,
        name=server_name,
        description="read sms",
        metadata={
            MCP_INTEGRATION_ID_METADATA_KEY: "int-1",
            MCP_SERVER_NAME_METADATA_KEY: server_name,
            MCP_DEVICE_ID_METADATA_KEY: device_id,
        },
    )


async def _dispatch(tool: StructuredTool, held: set[str]):
    with (
        patch(
            f"{MODULE}.resolve_tool",
            new=AsyncMock(return_value=ResolvedTool(tool.name, tool, is_integration=True)),
        ),
        patch(GRANTS_TABLE, new=AsyncMock(return_value={"dev-1": held})),
        patch(f"{MODULE}.capture"),
    ):
        return await dispatch_tool(user_id=USER_ID, tool_name=tool.name, data={}, config=CONFIG)


async def test_an_ungranted_device_tool_is_refused_and_never_invoked() -> None:
    tool = _device_tool()
    invoked = AsyncMock()
    with patch.object(StructuredTool, "ainvoke", invoked):
        result = await _dispatch(tool, held=set())

    assert result.ok is False
    assert result.error is not None
    assert result.error.kind == DispatchErrorKind.CAPABILITY_NOT_GRANTED
    assert "'sms_read'" in result.error.detail
    assert "Settings > Devices" in result.error.detail
    invoked.assert_not_awaited()


async def test_a_grant_on_another_capability_does_not_admit_the_tool() -> None:
    result = await _dispatch(_device_tool("sms_read"), held={"screen_capture"})

    assert result.error is not None
    assert result.error.kind == DispatchErrorKind.CAPABILITY_NOT_GRANTED


async def test_a_granted_device_tool_runs() -> None:
    result = await _dispatch(_device_tool("sms_read"), held={"sms_read"})

    assert result.ok is True
    assert result.output == "messages"
