"""The guards wrapped around every tool call.

Three things sit between the agent deciding to call a tool and the result coming
back, and each one exists because of a specific way a turn used to break:

* a **timeout**, because a hung integration call hung the entire chat forever;
* a **GraphBubbleUp re-raise**, because a HIL approval is raised as control
  flow through the same path an error takes — convert it and the approval card
  never reaches the user and the gated action is silently dropped;
* a **Command passthrough**, because a state-mutating tool's whole effect is
  its graph update, and stringifying it loses the update while looking like
  success.

None of the three had a test. All three are user-visible the moment they break.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import ToolMessage
from langgraph.errors import GraphInterrupt
from langgraph.prebuilt.tool_node import ToolInvocationError
from langgraph.types import Command
from pydantic import BaseModel, ValidationError
import pytest

from app.agents.tools.execute.execute_tool import execute
from app.agents.tools.execute.resolver import ResolvedTool
from app.constants.llm import TOOL_EXECUTION_TIMEOUT_SECONDS, TOOL_TIMEOUT_EXEMPT_TOOLS
from app.override.langgraph_bigtool.dynamic_tool_node import (
    format_tool_error,
    timeout_guarded_tool_call,
)
from tests.factories import make_tool_call

NODE = "app.override.langgraph_bigtool.dynamic_tool_node"
DISPATCH = "app.agents.tools.execute.dispatch"


def _request(name: str = "GMAIL_FETCH_MESSAGES", call_id: str = "c1") -> MagicMock:
    request = MagicMock()
    request.tool_call = {"name": name, "id": call_id, "args": {}}
    return request


class TestTimeoutGuard:
    async def test_a_hung_tool_is_cut_short_with_an_actionable_error(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        """Before this guard a hung provider call hung the whole chat: no reply, no error, the turn simply never ended."""
        monkeypatch.setattr(
            "app.override.langgraph_bigtool.dynamic_tool_node.TOOL_EXECUTION_TIMEOUT_SECONDS",
            0.01,
        )

        async def never_returns(_request: Any) -> ToolMessage:
            await asyncio.sleep(30)
            raise AssertionError("the guard let a hung call run to completion")

        result = await timeout_guarded_tool_call(_request(), never_returns)

        assert isinstance(result, ToolMessage)
        assert result.status == "error"
        assert result.tool_call_id == "c1"
        assert "timed out" in result.content

    async def test_the_timeout_message_warns_the_side_effect_may_have_landed(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        """A timed-out send may still have sent; the model must verify rather than blindly retry, or a timeout becomes a duplicate email."""
        monkeypatch.setattr(
            "app.override.langgraph_bigtool.dynamic_tool_node.TOOL_EXECUTION_TIMEOUT_SECONDS",
            0.01,
        )

        async def never_returns(_request: Any) -> ToolMessage:
            await asyncio.sleep(30)
            raise AssertionError("unreachable")

        result = await timeout_guarded_tool_call(_request("GMAIL_SEND_EMAIL"), never_returns)

        assert isinstance(result, ToolMessage)
        assert "may or may not have" in result.content
        assert "Verify" in result.content

    async def test_a_tool_that_finishes_in_time_is_untouched(self):
        """Control: the guard must be invisible on the happy path."""
        expected = ToolMessage(content="3 unread", tool_call_id="c1")

        async def quick(_request: Any) -> ToolMessage:
            return expected

        assert await timeout_guarded_tool_call(_request(), quick) is expected

    async def test_an_exempt_tool_is_allowed_to_outlive_the_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        """Orchestration tools manage their own lifecycle (a handoff waits on a whole subagent run); timing them out would kill work in progress."""
        monkeypatch.setattr(
            "app.override.langgraph_bigtool.dynamic_tool_node.TOOL_EXECUTION_TIMEOUT_SECONDS",
            0.01,
        )
        exempt = next(iter(TOOL_TIMEOUT_EXEMPT_TOOLS))
        expected = ToolMessage(content="subagent finished", tool_call_id="c1")

        async def slow(_request: Any) -> ToolMessage:
            await asyncio.sleep(0.05)
            return expected

        assert await timeout_guarded_tool_call(_request(exempt), slow) is expected

    async def test_bash_is_allowed_to_outlive_the_generic_bound(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        """Bash carries its own deadline all the way down to e2b's server-side command timeout, and advertises up to 300s to the model."""
        monkeypatch.setattr(
            "app.override.langgraph_bigtool.dynamic_tool_node.TOOL_EXECUTION_TIMEOUT_SECONDS",
            0.01,
        )
        expected = ToolMessage(content="exit_code: 0", tool_call_id="c1")

        async def slow(_request: Any) -> ToolMessage:
            await asyncio.sleep(0.05)
            return expected

        assert await timeout_guarded_tool_call(_request("bash"), slow) is expected

    async def test_a_proxied_call_comes_back_with_dispatchs_structured_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        """Dispatch_tool's timeout error names the REAL tool and tells the model a retry can duplicate the action; this node's text is generic."""
        monkeypatch.setattr(f"{DISPATCH}.TOOL_EXECUTION_TIMEOUT_SECONDS", 0.02)
        monkeypatch.setattr(f"{NODE}.TOOL_EXECUTION_TIMEOUT_SECONDS", 0.02)
        monkeypatch.setattr(f"{NODE}.TOOL_TIMEOUT_BACKSTOP_BUFFER_SECONDS", 0.3)
        # No accounts on record: the account lookup is the database, not this guard.
        monkeypatch.setattr(
            "app.agents.tools.execute.account_choice.get_account_record",
            AsyncMock(return_value=None),
        )

        hung = MagicMock()
        hung.name = "GMAIL_SEND_EMAIL"
        hung.args_schema = None

        async def never_returns(*_args: Any, **_kwargs: Any) -> None:
            await asyncio.sleep(5)

        hung.ainvoke = never_returns

        request = _request("execute")
        request.tool_call["args"] = {"tool_name": "GMAIL_SEND_EMAIL", "data": {}}

        async def run_the_proxy(_request: Any) -> ToolMessage:
            return await execute.ainvoke(
                make_tool_call(
                    "execute",
                    {
                        "task_description": "Sending the email",
                        "tool_name": "GMAIL_SEND_EMAIL",
                        "data": {},
                    },
                    "c1",
                ),
                config={"configurable": {"user_id": "6812f0b3c9a14e2b7d5a91cc"}},
            )

        resolved = ResolvedTool("GMAIL_SEND_EMAIL", hung, is_integration=True)
        with (
            patch(f"{DISPATCH}.resolve_tool", new=AsyncMock(return_value=resolved)),
            patch(f"{DISPATCH}.capture"),
        ):
            result = await timeout_guarded_tool_call(request, run_the_proxy)

        assert isinstance(result, ToolMessage)
        body = json.loads(result.text)
        assert body["error"] == "timeout"
        assert "GMAIL_SEND_EMAIL" in body["detail"]
        assert "verify" in body["next"].lower()

    def test_the_configured_timeout_is_long_enough_for_a_real_call(self):
        """A guard set to a few seconds would abort legitimate provider calls; this pins the value as a deliberate choice."""
        assert TOOL_EXECUTION_TIMEOUT_SECONDS >= 60


class TestControlFlowPassesThrough:
    async def test_an_approval_interrupt_is_not_converted_into_an_error(self):
        """A HIL approval is raised, not returned; catching it like a failure would drop the checkpoint, the approval card, and the gated action."""

        async def gated(_request: Any) -> ToolMessage:
            raise GraphInterrupt(())

        with pytest.raises(GraphInterrupt):
            await timeout_guarded_tool_call(_request(), gated)

    async def test_a_state_mutating_tools_command_comes_back_intact(self):
        """The tool's entire effect is this object; turning it into a message loses the state change while still looking like a result."""
        command = Command(update={"todos": [{"id": "a", "content": "one"}]})

        async def mutating(_request: Any) -> Command:
            return command

        assert await timeout_guarded_tool_call(_request("plan_tasks"), mutating) is command


class TestErrorText:
    def test_the_error_names_the_exception_type(self):
        """The model uses the type to tell a transient network failure from a permanently invalid one — one is worth retrying, the other is not."""
        assert format_tool_error(TimeoutError("upstream slow")) == (
            "Error: TimeoutError: upstream slow"
        )

    def test_an_exception_with_no_message_still_reads_as_an_error(self):
        assert format_tool_error(ValueError()).startswith("Error: ValueError:")

    def test_a_validation_error_from_a_running_tool_never_claims_it_did_not_run(self):
        """Arguments are checked before the body; a ValidationError after that may follow a side effect."""

        class _ProviderReply(BaseModel):
            message_id: str

        with pytest.raises(ValidationError) as caught:
            _ProviderReply.model_validate({})

        text = format_tool_error(ToolInvocationError("send_email", caught.value, {}, []))

        assert text.startswith("Error: ValidationError: 1 validation error for _ProviderReply")
        assert "message_id" in text
        assert "not run" not in text
        assert "Nothing happened" not in text

    def test_an_interrupt_is_raised_again_instead_of_formatted(self):
        """ToolNode hands a wrapper's exceptions to this formatter unfiltered, interrupts included."""
        interrupt = GraphInterrupt(())

        with pytest.raises(GraphInterrupt) as caught:
            format_tool_error(interrupt)

        assert caught.value is interrupt


async def _never_returns(_request: Any) -> ToolMessage:
    await asyncio.sleep(5)
    raise AssertionError("the guard let a hung call run to completion")


@pytest.fixture
def shrunk_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(f"{NODE}.TOOL_EXECUTION_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(f"{NODE}.TOOL_TIMEOUT_BACKSTOP_BUFFER_SECONDS", 0.02)


def _proxied(real_name: str) -> MagicMock:
    request = _request("execute")
    request.tool_call["args"] = {"tool_name": real_name, "data": {}}
    return request


@pytest.mark.usefixtures("shrunk_bounds")
class TestTimeoutText:
    """The exact text the model reads, and which name the error ToolMessage answers to."""

    async def test_a_plain_timeout_names_the_tool_and_the_bound(self) -> None:
        result = await timeout_guarded_tool_call(_request("GMAIL_SEND_EMAIL"), _never_returns)
        assert isinstance(result, ToolMessage)
        assert result.name == "GMAIL_SEND_EMAIL"
        assert result.content == (
            "Error: TimeoutError: 'GMAIL_SEND_EMAIL' timed out after 0.01s. The operation may "
            "or may not have completed on the provider side. Verify its effect before retrying."
        )

    async def test_a_proxied_timeout_names_the_real_tool_at_the_backstop_bound(self) -> None:
        result = await timeout_guarded_tool_call(_proxied("GMAIL_SEND_EMAIL"), _never_returns)
        assert isinstance(result, ToolMessage)
        assert result.name == "execute"
        assert result.text.startswith(
            "Error: TimeoutError: 'GMAIL_SEND_EMAIL' timed out after 0.03s."
        )

    async def test_a_proxied_exempt_tool_is_not_bounded_by_the_node(self) -> None:
        expected = ToolMessage(content="report ready", tool_call_id="c1")

        async def slow(_request: Any) -> ToolMessage:
            await asyncio.sleep(0.1)
            return expected

        assert await timeout_guarded_tool_call(_proxied("deep_research"), slow) is expected

    async def test_an_exempt_tool_that_times_out_itself_claims_no_bound(self) -> None:
        async def gives_up(_request: Any) -> ToolMessage:
            raise TimeoutError

        result = await timeout_guarded_tool_call(_request("deep_research"), gives_up)
        assert isinstance(result, ToolMessage)
        assert result.content == (
            "Error: TimeoutError: 'deep_research' timed out. The operation may or may not "
            "have completed on the provider side. Verify its effect before retrying."
        )
