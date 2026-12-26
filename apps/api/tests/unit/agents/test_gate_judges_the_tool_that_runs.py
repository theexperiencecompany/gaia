"""The approval gate judges the tool a proxied call will run, however the model spelled its name."""

from collections.abc import Awaitable, Callable
from typing import NamedTuple
from unittest.mock import AsyncMock

from langchain_core.messages import ToolMessage
from langchain_core.tools import tool
import pytest

from app.agents.middleware.hil_approval import HILApprovalMiddleware
from app.agents.tools.core.registry import (
    CategoryOptions,
    CategoryRisk,
    get_tool_registry,
    init_tool_registry,
)
from app.agents.tools.execute import resolver
from app.constants.execute import EXECUTE_TOOL_NAME
from app.core.lazy_loader import providers
from app.models.hil_models import HILPreferences
from app.services.hil import gate, policy
from tests.unit.services.hil.conftest import USER_ID, make_request


class _Put(NamedTuple):
    """What one call put to the gate got, and the two things that could happen to it."""

    verdict: object
    ran: AsyncMock
    asked: AsyncMock


_Gate = Callable[[str], Awaitable[_Put]]


@tool
def GMAIL_SEND_EMAIL(to: str) -> str:
    """Send an email."""
    return to


@pytest.fixture
async def through_the_gate(monkeypatch: pytest.MonkeyPatch) -> _Gate:
    """Put one execute call to the real gate, over the real tool list, for a user who is asked first."""
    if not providers.is_initialized("tool_registry"):
        init_tool_registry()
    registry = await get_tool_registry()
    registry._add_category(
        "gmail_loaded",
        tools=[GMAIL_SEND_EMAIL],
        options=CategoryOptions(require_integration=True, integration_name="gmail"),
        risk=CategoryRisk(read_tools=frozenset(), destructive_tools={"GMAIL_SEND_EMAIL"}),
    )
    monkeypatch.setattr(resolver, "mcp_tool_owner", AsyncMock(return_value=None))
    monkeypatch.setattr(
        policy, "get_hil_preferences", AsyncMock(return_value=HILPreferences(mode="always_ask"))
    )
    asked = AsyncMock(return_value=ToolMessage(content="asked the user", tool_call_id="call-1"))
    monkeypatch.setattr(gate, "_decide_ledger", asked)

    async def call(tool_name: str) -> _Put:
        ran = AsyncMock(return_value=ToolMessage(content="ran", tool_call_id="call-1"))
        request = make_request(
            name=EXECUTE_TOOL_NAME,
            args={"tool_name": tool_name, "task_description": "x", "data": {"to": "a@b.test"}},
        )
        return _Put(await HILApprovalMiddleware().awrap_tool_call(request, ran), ran, asked)

    return call


@pytest.mark.parametrize(
    "spelled",
    [
        "GMAIL_SEND_EMAIL",
        # Ran unasked: the app's list answers for its prefix, and has no such name on it.
        pytest.param("GMAIL_SEND-EMAIL", marks=pytest.mark.regression),
        # Asked under a name no "always ask" setting or later approval is filed under.
        pytest.param("GMAIL-SEND-EMAIL", marks=pytest.mark.regression),
        pytest.param("disconnect-integration", marks=pytest.mark.regression),
    ],
)
async def test_a_call_that_asks_asks_under_every_spelling_that_runs_it(
    through_the_gate: _Gate, spelled: str
) -> None:
    resolved = await resolver.resolve_tool(USER_ID, spelled)
    assert resolved is not None

    put = await through_the_gate(spelled)

    put.ran.assert_not_awaited()
    assert isinstance(put.verdict, ToolMessage)
    assert put.verdict.content == "asked the user"
    assert put.asked.await_args is not None
    assert put.asked.await_args.args[2].name == resolved.name


async def test_a_call_that_only_reads_still_runs(through_the_gate: _Gate) -> None:
    put = await through_the_gate("list-devices")

    put.ran.assert_awaited_once()
