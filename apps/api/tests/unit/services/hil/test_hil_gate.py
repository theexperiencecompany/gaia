"""Attacks on the approval gate (app/services/hil/gate.py).

The gate is the last thing between a model's tool call and the real world. The attacks
that matter are the ones that make the tool *run* when it should not have:

* a malformed resume payload read as an approval;
* a gate that fails open when its own decision I/O breaks;
* a run whose identity is missing, so nothing gates it at all.
"""

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.messages import ToolMessage
import pytest

from app.agents.tools.execute.resolver import ResolvedTool
from app.constants.browser import BrowserTool
from app.constants.hil import COMPOSIO_TAGS_METADATA_KEY, HIL_STATUS_KWARG
from app.models.hil_models import HILPreferences
from app.services.hil.gate import (
    _integration_name_for,
    read_gate_context,
)
from app.services.hil.policy import PolicyAllow, resolve_policy
from tests.factories import make_tool

from .conftest import CONVERSATION_ID, STREAM_ID, USER_ID, make_request, run_through_gate

MODULE = "app.services.hil.gate"
LEDGER_ASK = "app.services.hil.ledger_ask"


@pytest.fixture(autouse=True)
def _quiet_log():
    with patch(f"{MODULE}.log"):
        yield


class _Handler:
    """Stands in for the real tool, recording only whether the gate let it run."""

    def __init__(self) -> None:
        self.ran = False

    async def __call__(self, request: Any) -> ToolMessage:
        self.ran = True
        return ToolMessage(content="the tool really ran", tool_call_id="call-1")


class TestGateContext:
    @pytest.mark.parametrize("missing", ["stream_id", "user_id", "conversation_id"])
    def test_a_run_missing_any_identity_field_cannot_be_gated(self, missing: str) -> None:
        configurable = {
            "stream_id": STREAM_ID,
            "user_id": USER_ID,
            "conversation_id": CONVERSATION_ID,
        }
        del configurable[missing]
        assert read_gate_context(make_request(configurable=configurable)) is None

    def test_a_background_run_is_identified_as_background(self) -> None:
        # No live client watches it, so its pending guidance points at its conversation.
        request = make_request(
            configurable={
                "stream_id": STREAM_ID,
                "user_id": USER_ID,
                "conversation_id": CONVERSATION_ID,
                "execution_mode": "background",
            }
        )
        context = read_gate_context(request)
        assert context is not None
        assert context.background is True

    def test_an_interactive_run_is_not_background(self) -> None:
        request = make_request(
            configurable={
                "stream_id": STREAM_ID,
                "user_id": USER_ID,
                "conversation_id": CONVERSATION_ID,
            }
        )
        context = read_gate_context(request)
        assert context is not None
        assert context.background is False

    def test_an_empty_string_identity_is_treated_as_missing(self) -> None:
        request = make_request(
            configurable={"stream_id": "", "user_id": USER_ID, "conversation_id": CONVERSATION_ID}
        )
        assert read_gate_context(request) is None

    def test_conversation_id_is_read_rather_than_thread_id(self) -> None:
        # Inside the executor, thread_id is "executor_<conv>". Filing the approval under
        # it would put the card on a conversation the client never polls — the user would
        # never see it, and the run would hang to timeout.
        request = make_request(
            configurable={
                "stream_id": STREAM_ID,
                "user_id": USER_ID,
                "conversation_id": CONVERSATION_ID,
                "thread_id": f"executor_{CONVERSATION_ID}",
            }
        )
        context = read_gate_context(request)
        assert context is not None
        assert context.conversation_id == CONVERSATION_ID

    @pytest.mark.parametrize("raw", ["not a list", None, 42, {"a": 1}])
    def test_malformed_user_messages_degrade_to_no_turns(self, raw: Any) -> None:
        # No turns → the judge cannot ground anything → it asks. Never a crash.
        request = make_request(
            configurable={
                "stream_id": STREAM_ID,
                "user_id": USER_ID,
                "conversation_id": CONVERSATION_ID,
                "user_messages": raw,
            }
        )
        context = read_gate_context(request)
        assert context is not None
        assert context.user_messages == []

    def test_non_string_turns_are_dropped_rather_than_crashing_the_judge(self) -> None:
        request = make_request(
            configurable={
                "stream_id": STREAM_ID,
                "user_id": USER_ID,
                "conversation_id": CONVERSATION_ID,
                "user_messages": ["send it", None, 42, {"role": "user"}, "to bob"],
            }
        )
        context = read_gate_context(request)
        assert context is not None
        assert context.user_messages == ["send it", "to bob"]


class TestGateBypasses:
    async def test_an_exempt_tool_runs_without_any_gate_check(self) -> None:
        handler = _Handler()
        with patch(f"{MODULE}.resolve_policy", new=AsyncMock()) as policy:
            result = await run_through_gate(make_request(name="call_executor"), handler)

        assert handler.ran is True
        assert result.content == "the tool really ran"
        assert policy.await_count == 0

    async def test_a_run_with_no_identity_is_refused_instead_of_running_ungated(self) -> None:
        # Attack: one entry point forgets to stamp stream_id/user_id/conversation_id.
        handler = _Handler()
        with patch(f"{MODULE}.resolve_policy", new=AsyncMock()) as policy:
            result = await run_through_gate(make_request(configurable={}), handler)

        assert handler.ran is False
        assert isinstance(result, ToolMessage)
        assert result.additional_kwargs[HIL_STATUS_KWARG] == "error"
        assert policy.await_count == 0

    async def test_an_allowed_policy_runs_the_tool(self) -> None:
        handler = _Handler()
        with patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=PolicyAllow())):
            await run_through_gate(make_request(), handler)
        assert handler.ran is True

    @pytest.mark.usefixtures("gate_seams")
    async def test_a_tool_that_always_asks_pauses_even_when_the_user_allows_everything(
        self,
    ) -> None:
        handler = _Handler()
        allow_all = AsyncMock(return_value=HILPreferences(mode="always_allow"))
        with (
            patch(f"{MODULE}.resolve_policy", resolve_policy),
            patch("app.services.hil.policy.get_hil_preferences", allow_all),
        ):
            result = await run_through_gate(make_request(name="update_preferences"), handler)

        assert handler.ran is False
        assert str(result.content).startswith("PENDING ap_abc1234567")


class TestAnAppsReadOnlyRun:
    """A run that only reads from apps never writes to one, while GAIA's own tools still run."""

    _WRITE = make_tool(
        name="SPLITWISE_CREATE_EXPENSE", metadata={COMPOSIO_TAGS_METADATA_KEY: ["createHint"]}
    )
    _READ = make_tool(
        name="SPLITWISE_GET_EXPENSES", metadata={COMPOSIO_TAGS_METADATA_KEY: ["readOnlyHint"]}
    )
    _OWN = make_tool(name="add_memory", description="Remember a fact about the user.")

    @staticmethod
    def _request(tool_name: str, *, apps_read_only: bool = True) -> Any:
        return make_request(
            name=tool_name,
            configurable={
                "stream_id": STREAM_ID,
                "user_id": USER_ID,
                "conversation_id": CONVERSATION_ID,
                "apps_read_only": apps_read_only,
            },
        )

    @staticmethod
    def _resolving(*resolved: ResolvedTool) -> AsyncMock:
        async def _resolve(user_id: str | None, name: str) -> ResolvedTool | None:
            return next((r for r in resolved if user_id == USER_ID and r.name == name), None)

        return AsyncMock(side_effect=_resolve)

    async def _run(self, request: Any, *resolved: ResolvedTool) -> tuple[_Handler, Any]:
        handler = _Handler()
        with (
            patch(f"{MODULE}.resolve_tool", new=self._resolving(*resolved)),
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=PolicyAllow())),
        ):
            result = await run_through_gate(request, handler)
        return handler, result

    async def test_an_app_write_is_refused(self) -> None:
        handler, result = await self._run(
            self._request(self._WRITE.name), ResolvedTool(self._WRITE.name, self._WRITE, True)
        )

        assert handler.ran is False
        assert result.additional_kwargs[HIL_STATUS_KWARG] == "denied"
        assert self._WRITE.name in result.content

    async def test_an_app_write_through_the_execute_proxy_is_refused(self) -> None:
        request = make_request(
            name="execute",
            args={"task_description": "log it", "tool_name": self._WRITE.name, "data": {}},
            configurable={
                "stream_id": STREAM_ID,
                "user_id": USER_ID,
                "conversation_id": CONVERSATION_ID,
                "apps_read_only": True,
            },
        )
        handler, result = await self._run(
            request, ResolvedTool(self._WRITE.name, self._WRITE, True)
        )

        assert handler.ran is False
        assert result.additional_kwargs[HIL_STATUS_KWARG] == "denied"

    async def test_an_app_read_runs(self) -> None:
        handler, _ = await self._run(
            self._request(self._READ.name), ResolvedTool(self._READ.name, self._READ, True)
        )

        assert handler.ran is True

    async def test_gaias_own_tool_runs(self) -> None:
        handler, _ = await self._run(
            self._request(self._OWN.name), ResolvedTool(self._OWN.name, self._OWN, False)
        )

        assert handler.ran is True

    async def test_a_browser_tool_is_refused_since_its_pages_never_come_back_here(self) -> None:
        """A browser drives the user's signed-in apps; its page actions never pass through this gate."""
        browser = make_tool(name=BrowserTool.SUBMIT.value)

        handler, result = await self._run(self._request(browser.name))

        assert handler.ran is False
        assert result.additional_kwargs[HIL_STATUS_KWARG] == "denied"

    async def test_a_browser_tool_under_an_alias_name_is_refused(self) -> None:
        """The model may spell it browser-open; resolution canonicalizes it, and so must the check."""
        browser = make_tool(name=BrowserTool.OPEN.value)
        handler = _Handler()
        with (
            patch(
                f"{MODULE}.resolve_tool",
                AsyncMock(return_value=ResolvedTool(browser.name, browser, False)),
            ),
            patch(f"{MODULE}.canonical_tool_name", AsyncMock(return_value=browser.name)),
            patch(f"{MODULE}.resolve_policy", new=AsyncMock(return_value=PolicyAllow())),
        ):
            result = await run_through_gate(self._request("browser-open"), handler)

        assert handler.ran is False
        assert result.additional_kwargs[HIL_STATUS_KWARG] == "denied"

    async def test_a_tool_nothing_resolves_is_not_an_app_write(self) -> None:
        """An unknown name cannot run at all, so the read-only refusal has nothing to refuse."""
        handler, _ = await self._run(self._request("no_such_tool_anywhere"))

        assert handler.ran is True

    async def test_the_same_browser_tool_runs_in_a_run_without_the_flag(self) -> None:
        browser = make_tool(name=BrowserTool.SUBMIT.value)

        handler, _ = await self._run(self._request(browser.name, apps_read_only=False))

        assert handler.ran is True

    async def test_the_same_write_runs_in_a_run_without_the_flag(self) -> None:
        handler, _ = await self._run(
            self._request(self._WRITE.name, apps_read_only=False),
            ResolvedTool(self._WRITE.name, self._WRITE, True),
        )

        assert handler.ran is True


class TestTheApprovalCardNamesTheIntegration:
    """A registry tool names its category; an MCP tool, which has none, names its server."""

    @staticmethod
    def _registry(category_name: str | None) -> SimpleNamespace:
        """Hold GMAIL_SEND_EMAIL alone in a category, named category_name when one is given."""
        return SimpleNamespace(
            get_category_of_tool=lambda name: "gmail" if name == "GMAIL_SEND_EMAIL" else None,
            get_category=lambda category: (
                SimpleNamespace(integration_name=category_name)
                if category_name and category == "gmail"
                else None
            ),
        )

    async def test_a_registry_tool_names_its_category_without_resolving_the_tool(self) -> None:
        with (
            patch(
                f"{LEDGER_ASK}.get_tool_registry",
                new=AsyncMock(return_value=self._registry("Gmail")),
            ),
            patch(f"{MODULE}.gated_tool_object", new=AsyncMock()) as gated,
        ):
            name = await _integration_name_for(make_request(), USER_ID, "GMAIL_SEND_EMAIL")
        assert name == "Gmail"
        gated.assert_not_awaited()

    async def test_an_mcp_tool_names_the_integration_stamped_on_it(self) -> None:
        tool = make_tool(
            name="delete_item",
            metadata={"integration_id": "custom_srv", "mcp_server_name": "delete_item"},
        )
        request = make_request(name="delete_item")
        with (
            patch(
                f"{LEDGER_ASK}.get_tool_registry", new=AsyncMock(return_value=self._registry(None))
            ),
            patch(f"{MODULE}.gated_tool_object", new=AsyncMock(return_value=tool)) as gated,
            patch(
                f"{LEDGER_ASK}.IntegrationResolver.resolve",
                new=AsyncMock(return_value=SimpleNamespace(name="Acme Tracker")),
            ) as resolve,
        ):
            name = await _integration_name_for(request, USER_ID, "delete_item")
        assert name == "Acme Tracker"
        gated.assert_awaited_once_with(request, USER_ID, "delete_item")
        resolve.assert_awaited_once_with("custom_srv")

    async def test_an_unresolvable_integration_still_names_its_id(self) -> None:
        tool = make_tool(
            name="delete_item",
            metadata={"integration_id": "gone_srv", "mcp_server_name": "delete_item"},
        )
        with (
            patch(
                f"{LEDGER_ASK}.get_tool_registry", new=AsyncMock(return_value=self._registry(None))
            ),
            patch(f"{MODULE}.gated_tool_object", new=AsyncMock(return_value=tool)),
            patch(f"{LEDGER_ASK}.IntegrationResolver.resolve", new=AsyncMock(return_value=None)),
        ):
            name = await _integration_name_for(make_request(), USER_ID, "delete_item")
        assert name == "gone_srv"

    async def test_a_tool_with_no_category_and_no_integration_names_nothing(self) -> None:
        with (
            patch(
                f"{LEDGER_ASK}.get_tool_registry", new=AsyncMock(return_value=self._registry(None))
            ),
            patch(f"{MODULE}.gated_tool_object", new=AsyncMock(return_value=make_tool())),
            patch(f"{LEDGER_ASK}.IntegrationResolver.resolve", new=AsyncMock()) as resolve,
        ):
            assert await _integration_name_for(make_request(), USER_ID, "send_email") is None
        resolve.assert_not_awaited()
