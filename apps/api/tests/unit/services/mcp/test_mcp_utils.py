"""Unit tests for app.services.mcp.mcp_utils module.

Tests cover:
- wrap_tool_with_null_filter: null filtering, auth re-raise, connection error callback,
  user-friendly error messages
- wrap_tools_with_null_filter: batch wrapping

Symbols the fix adds are reached through their modules: the regression lane replays the
marked tests on the base revision, where a from-import would break collection instead of
failing the test.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from langchain_core.tools import BaseTool
from mcp.types import CallToolResult, TextContent, Tool
import pytest

from app.constants import mcp as mcp_constants
from app.constants.mcp import MCP_TOOL_NAME_MAX_CHARS
from app.services.mcp import mcp_errors
from app.services.mcp.langchain_adapter import SanitizingLangChainAdapter
from app.services.mcp.mcp_errors import MCPAuthorizationRequiredError
from app.services.mcp.mcp_utils import (
    _CONNECTION_ERROR_PATTERNS,
    gaia_tool_names,
    source_prefixed_tool_name,
    wrap_tool_with_null_filter,
    wrap_tools_with_null_filter,
)
from app.utils import errors
from tests.helpers import captured_wide_event, unchecked

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_tool(name: str = "test_tool", arun: AsyncMock | None = None) -> BaseTool:
    """Create a minimal BaseTool mock that behaves like a real LangChain tool."""
    tool = MagicMock(spec=BaseTool)
    tool.name = name
    tool.metadata = None
    tool._arun = arun or AsyncMock(return_value="ok")
    return tool


# ---------------------------------------------------------------------------
# wrap_tool_with_null_filter
# ---------------------------------------------------------------------------


class TestWrapToolWithNullFilter:
    """Tests for wrap_tool_with_null_filter — filters None kwargs before calling _arun."""

    async def test_filters_none_values(self) -> None:
        original = AsyncMock(return_value="result")
        tool = _make_tool(arun=original)

        wrapped = wrap_tool_with_null_filter(tool)
        result = await wrapped._arun(a=1, b=None, c="hello", d=None)

        assert result == "result"
        original.assert_awaited_once_with(a=1, c="hello")

    async def test_the_log_names_the_arguments_and_never_their_values(self) -> None:
        wrapped = wrap_tool_with_null_filter(_make_tool())

        with patch("app.services.mcp.mcp_utils.log") as log:
            await wrapped._arun(token="s3cret", b=None, a=1)

        log.debug.assert_called_once_with(
            "[MCP] MCP tool call args filtered",
            name="test_tool",
            sent=["a", "token"],
            dropped=["b"],
        )

    async def test_passes_all_non_none_values(self) -> None:
        original = AsyncMock(return_value="ok")
        tool = _make_tool(arun=original)

        wrapped = wrap_tool_with_null_filter(tool)
        await wrapped._arun(x=0, y="", z=False)

        # 0, empty string, False are NOT None — should be passed through
        original.assert_awaited_once_with(x=0, y="", z=False)

    async def test_empty_kwargs_still_calls_original(self) -> None:
        original = AsyncMock(return_value="ok")
        tool = _make_tool(arun=original)

        wrapped = wrap_tool_with_null_filter(tool)
        await wrapped._arun()

        original.assert_awaited_once_with()

    async def test_returns_original_result_on_success(self) -> None:
        original = AsyncMock(return_value={"data": [1, 2, 3]})
        tool = _make_tool(arun=original)

        wrapped = wrap_tool_with_null_filter(tool)
        result = await wrapped._arun(q="test")

        assert result == {"data": [1, 2, 3]}

    # --- Auth error re-raise ---

    async def test_reraises_401_error(self) -> None:
        original = AsyncMock(side_effect=Exception("HTTP 401 Unauthorized"))
        tool = _make_tool(arun=original)

        wrapped = wrap_tool_with_null_filter(tool)
        with pytest.raises(Exception, match="401"):
            await wrapped._arun()

    @pytest.mark.regression
    async def test_a_401_on_a_stamped_tool_asks_the_user_to_sign_in_again(self) -> None:
        """Regression: the raw 401 reached the agent as text, with no reconnect card and a retry."""
        tool = _make_tool(arun=AsyncMock(side_effect=Exception("HTTP 401 Unauthorized")))
        tool.metadata = {"integration_id": "readai"}

        wrapped = wrap_tool_with_null_filter(tool)
        with pytest.raises(errors.IntegrationNotConnectedError) as raised:
            await wrapped._arun()

        assert (raised.value.integration_id, raised.value.integration_name) == ("readai", None)
        assert raised.value.grant_died is True
        assert (
            raised.value.why
            == "The MCP server rejected the stored credentials: HTTP 401 Unauthorized"
        )
        assert str(raised.value.__cause__) == "HTTP 401 Unauthorized"

    @pytest.mark.regression
    async def test_a_reconnect_with_no_token_asks_the_user_to_sign_in(self) -> None:
        """The standalone-auth MCP whose token is gone: the reconnect itself cannot authenticate."""
        tool = _make_tool(arun=AsyncMock(side_effect=Exception("connection closed")))
        tool.metadata = {"integration_id": "readai"}
        reconnect = AsyncMock(side_effect=MCPAuthorizationRequiredError("readai"))

        wrapped = wrap_tool_with_null_filter(tool, reconnect_and_retry=reconnect)
        with pytest.raises(errors.IntegrationNotConnectedError) as raised:
            await wrapped._arun()

        reconnect.assert_awaited_once()
        assert raised.value.integration_id == "readai"
        assert isinstance(raised.value.__cause__, MCPAuthorizationRequiredError)
        assert str(raised.value.__cause__) == (
            "No valid token for readai. "
            "OAuth authorization required - user must complete the OAuth flow."
        )

    @pytest.mark.parametrize("rejection", ["HTTP 401", "Request UNAUTHORIZED by server"])
    async def test_a_reconnect_the_server_still_rejects_asks_the_user_to_sign_in(
        self, rejection: str
    ) -> None:
        tool = _make_tool(arun=AsyncMock(side_effect=Exception("connection closed")))
        tool.metadata = {"integration_id": "readai"}
        retry_error = Exception(rejection)
        reconnect = AsyncMock(side_effect=retry_error)

        wrapped = wrap_tool_with_null_filter(tool, reconnect_and_retry=reconnect)
        with pytest.raises(errors.IntegrationNotConnectedError) as raised:
            await wrapped._arun()

        assert raised.value.__cause__ is retry_error
        assert raised.value.why == f"The MCP server rejected the stored credentials: {rejection}"

    async def test_a_reconnect_failing_for_another_reason_is_reported_not_raised(self) -> None:
        tool = _make_tool(arun=AsyncMock(side_effect=Exception("connection closed")))
        tool.metadata = {"integration_id": "readai"}
        reconnect = AsyncMock(side_effect=Exception("server busy"))

        wrapped = wrap_tool_with_null_filter(tool, reconnect_and_retry=reconnect)

        assert await wrapped._arun() == "MCP tool error after reconnect: server busy"

    @pytest.mark.regression
    async def test_a_terminated_session_reconnects_and_retries(self) -> None:
        """Regression: an expired MCP session (HTTP 404) failed every call until the pod restarted."""
        tool = _make_tool(arun=AsyncMock(side_effect=Exception("Session terminated")))
        evict = MagicMock()
        reconnect = AsyncMock(return_value="recovery: 82%")

        wrapped = wrap_tool_with_null_filter(
            tool, on_connection_error=evict, reconnect_and_retry=reconnect
        )

        assert await wrapped._arun(day="today") == "recovery: 82%"
        evict.assert_called_once()
        reconnect.assert_awaited_once_with(tool.name, {"day": "today"})

    async def test_reraises_unauthorized_error_case_insensitive(self) -> None:
        original = AsyncMock(side_effect=Exception("Access Unauthorized for user"))
        tool = _make_tool(arun=original)

        wrapped = wrap_tool_with_null_filter(tool)
        with pytest.raises(Exception, match="Unauthorized"):
            await wrapped._arun()

    # --- Connection error callback ---

    @pytest.mark.parametrize(
        "error_pattern",
        [
            "timeout",
            "Connection Reset by peer",
            "Broken Pipe occurred",
            "Unexpected EOF while reading",
            "EOFError in stream",
            "Connection Refused on port 8080",
            "Connection Closed unexpectedly",
            "Server Disconnected",
            "Connect call failed",
            "Network Unreachable",
            "No route to host",
            "Not Connected to server",
            "Session Closed",
            "Session Expired",
            "SSL handshake failed",
            "Certificate verify failed",
        ],
    )
    async def test_connection_error_triggers_callback(self, error_pattern: str) -> None:
        original = AsyncMock(side_effect=Exception(error_pattern))
        tool = _make_tool(arun=original)
        callback = MagicMock()

        wrapped = wrap_tool_with_null_filter(tool, on_connection_error=callback)
        result = await wrapped._arun()

        callback.assert_called_once()
        assert isinstance(result, str)

    async def test_connection_error_no_callback_still_returns_message(self) -> None:
        original = AsyncMock(side_effect=Exception("Connection Refused"))
        tool = _make_tool(arun=original)

        wrapped = wrap_tool_with_null_filter(tool, on_connection_error=None)
        result = await wrapped._arun()

        assert "MCP tool error" in result

    async def test_async_callback_raises_type_error(self) -> None:
        original = AsyncMock(side_effect=Exception("timeout occurred"))
        tool = _make_tool(arun=original)

        async def async_callback() -> None:
            pass

        wrapped = wrap_tool_with_null_filter(tool, on_connection_error=unchecked(async_callback))
        with pytest.raises(TypeError, match="synchronous callable"):
            await wrapped._arun()

    # --- User-friendly error messages ---

    async def test_undefined_property_error_message(self) -> None:
        original = AsyncMock(
            side_effect=Exception("Cannot read properties of undefined (reading 'foo')")
        )
        tool = _make_tool(arun=original)

        wrapped = wrap_tool_with_null_filter(tool)
        result = await wrapped._arun()

        assert "internal error" in result
        assert "bug in the MCP server" in result

    async def test_timeout_error_message(self) -> None:
        # Timeouts are matched by exception TYPE (not a "timeout" substring in an
        # arbitrary tool error), so a real TimeoutError gets the timed-out message.
        original = AsyncMock(side_effect=TimeoutError("Request timeout after 30s"))
        tool = _make_tool(arun=original)

        wrapped = wrap_tool_with_null_filter(tool)
        result = await wrapped._arun()

        assert "timed out" in result
        assert "try again" in result.lower()

    async def test_timeout_substring_in_generic_error_not_rebranded(self) -> None:
        # A non-timeout exception that merely contains the word "timeout" must NOT
        # be rebranded as an MCP server timeout.
        original = AsyncMock(side_effect=Exception("Request timeout after 30s"))
        tool = _make_tool(arun=original)

        wrapped = wrap_tool_with_null_filter(tool)
        result = await wrapped._arun()

        assert "timed out" not in result
        assert "MCP tool error" in result

    async def test_generic_error_returns_mcp_tool_error(self) -> None:
        original = AsyncMock(side_effect=Exception("Something completely unexpected"))
        tool = _make_tool(arun=original)

        wrapped = wrap_tool_with_null_filter(tool)
        result = await wrapped._arun()

        assert result == "MCP tool error: Something completely unexpected"

    async def test_returned_tool_is_same_object(self) -> None:
        tool = _make_tool()
        returned = wrap_tool_with_null_filter(tool)
        assert returned is tool


class TestAFailedToolCallIsLogged:
    """Every failure names its integration, tool and fault in one warning; the model's text is unchanged."""

    @staticmethod
    def _server_tool(result: CallToolResult) -> BaseTool:
        connector = MagicMock()
        connector.call_tool = AsyncMock(return_value=result)
        server_tool = Tool(
            name="send-email",
            description="Send an email.",
            inputSchema={"type": "object", "properties": {"to": {"type": "string"}}},
        )
        tool = SanitizingLangChainAdapter()._convert_tool(server_tool, connector)
        assert tool is not None
        tool.metadata = {**(tool.metadata or {}), "integration_id": "resend"}
        return wrap_tool_with_null_filter(tool)

    @pytest.mark.regression
    async def test_a_result_the_server_marked_as_an_error_is_logged_and_still_read_by_the_model(
        self,
    ) -> None:
        """Regression: Resend's send-email answered isError (HTTP 500) and Loki had no line naming it."""
        failure = "Failed to send email: HTTP 500 Internal Server Error"
        tool = self._server_tool(
            CallToolResult(content=[TextContent(type="text", text=failure)], isError=True)
        )

        async with captured_wide_event() as event:
            result = await tool.ainvoke({"to": "someone@example.com"})

        assert result == failure
        (warning,) = event["warnings"]
        assert warning["msg"].endswith("MCP tool failed")
        assert (warning["integration_id"], warning["tool_name"]) == ("resend", "send-email")
        assert warning["error_type"] == "McpToolResultError"
        assert warning["error"] == failure
        assert warning["after_reconnect"] is False
        assert "someone@example.com" not in repr(warning)

    async def test_a_successful_result_logs_no_failure(self) -> None:
        tool = self._server_tool(CallToolResult(content=[TextContent(type="text", text="sent")]))

        async with captured_wide_event() as event:
            result = await tool.ainvoke({"to": "someone@example.com"})

        assert result == "sent"
        assert "warnings" not in event

    async def test_a_raised_http_error_logs_its_status_and_a_bounded_message(self) -> None:
        response = httpx.Response(503, request=httpx.Request("POST", "https://mcp.test/mcp"))
        error = httpx.HTTPStatusError("x" * 1000, request=response.request, response=response)
        tool = _make_tool(name="send-email", arun=AsyncMock(side_effect=error))
        tool.metadata = {"integration_id": "resend"}

        async with captured_wide_event() as event:
            result = await wrap_tool_with_null_filter(tool)._arun()

        assert result == f"MCP tool error: {'x' * 1000}"
        (warning,) = event["warnings"]
        assert (warning["integration_id"], warning["http_status"]) == ("resend", 503)
        assert warning["error_type"] == "HTTPStatusError"
        assert warning["error"] == "x" * mcp_constants.MCP_TOOL_FAILURE_LOG_MAX_CHARS
        assert warning["after_reconnect"] is False

    async def test_a_retry_that_also_fails_logs_both_attempts(self) -> None:
        tool = _make_tool(arun=AsyncMock(side_effect=Exception("connection closed")))
        tool.metadata = {"integration_id": "readai"}
        reconnect = AsyncMock(side_effect=Exception("server busy"))

        async with captured_wide_event() as event:
            result = await wrap_tool_with_null_filter(tool, reconnect_and_retry=reconnect)._arun()

        assert result == "MCP tool error after reconnect: server busy"
        failures = [w for w in event["warnings"] if w["msg"].endswith("MCP tool failed")]
        assert [(w["error"], w["after_reconnect"]) for w in failures] == [
            ("connection closed", False),
            ("server busy", True),
        ]

    async def test_a_retry_the_server_marks_as_an_error_reaches_the_model_unchanged(self) -> None:
        tool = _make_tool(arun=AsyncMock(side_effect=Exception("connection closed")))
        reconnect = AsyncMock(side_effect=mcp_errors.McpToolResultError("quota exceeded"))

        async with captured_wide_event() as event:
            result = await wrap_tool_with_null_filter(tool, reconnect_and_retry=reconnect)._arun()

        assert result == "quota exceeded"
        failures = [w for w in event["warnings"] if w["msg"].endswith("MCP tool failed")]
        assert [(w["error_type"], w["after_reconnect"]) for w in failures] == [
            ("Exception", False),
            ("McpToolResultError", True),
        ]


class TestAnAuthFailureInsideAResult:
    """An integration declares the error codes its server returns in a result body for a dead token."""

    REJECTION = (
        "Error: [read-data-schema]: INVALID_API_KEY: Verify your API key and account access."
    )

    def _posthog_tool(self, arun: AsyncMock) -> BaseTool:
        tool = _make_tool(arun=arun)
        tool.metadata = {"integration_id": "posthog"}
        return tool

    @pytest.mark.regression
    async def test_a_declared_code_renews_the_grant_and_retries_once(self) -> None:
        """Regression: PostHog answered INVALID_API_KEY in a result, nothing refreshed, the model gave up."""
        tool = self._posthog_tool(
            AsyncMock(side_effect=mcp_errors.McpToolResultError(self.REJECTION))
        )
        evict, renew = MagicMock(), AsyncMock(return_value=True)
        reconnect = AsyncMock(return_value="schema: events")

        wrapped = wrap_tool_with_null_filter(
            tool,
            on_connection_error=evict,
            reconnect_and_retry=reconnect,
            result_auth_error_codes=("INVALID_API_KEY",),
            renew_rejected_grant=renew,
        )

        assert await wrapped._arun(table="events") == "schema: events"
        evict.assert_called_once()
        renew.assert_awaited_once_with()
        reconnect.assert_awaited_once_with(tool.name, {"table": "events"})

    @pytest.mark.regression
    async def test_a_declared_code_surviving_the_renewal_asks_the_user_to_sign_in(self) -> None:
        tool = self._posthog_tool(
            AsyncMock(side_effect=mcp_errors.McpToolResultError(self.REJECTION))
        )
        reconnect = AsyncMock(side_effect=mcp_errors.McpToolResultError(self.REJECTION))

        wrapped = wrap_tool_with_null_filter(
            tool,
            on_connection_error=MagicMock(),
            reconnect_and_retry=reconnect,
            result_auth_error_codes=("INVALID_API_KEY",),
            renew_rejected_grant=AsyncMock(return_value=True),
        )
        with pytest.raises(errors.IntegrationNotConnectedError) as raised:
            await wrapped._arun()

        reconnect.assert_awaited_once()
        assert (raised.value.integration_id, raised.value.grant_died) == ("posthog", True)
        assert (
            raised.value.why == f"The MCP server rejected the stored credentials: {self.REJECTION}"
        )

    @pytest.mark.parametrize(
        ("reconnect", "renew"), [(None, AsyncMock(return_value=True)), (AsyncMock(), None)]
    )
    async def test_a_tool_that_cannot_renew_and_reconnect_asks_the_user_to_sign_in(
        self, reconnect: AsyncMock | None, renew: AsyncMock | None
    ) -> None:
        tool = self._posthog_tool(
            AsyncMock(side_effect=mcp_errors.McpToolResultError(self.REJECTION))
        )

        wrapped = wrap_tool_with_null_filter(
            tool,
            reconnect_and_retry=reconnect,
            result_auth_error_codes=("INVALID_API_KEY",),
            renew_rejected_grant=renew,
        )
        with pytest.raises(errors.IntegrationNotConnectedError) as raised:
            await wrapped._arun()

        assert raised.value.integration_id == "posthog"
        assert (
            raised.value.why == f"The MCP server rejected the stored credentials: {self.REJECTION}"
        )
        assert str(raised.value.__cause__) == self.REJECTION

    @pytest.mark.regression
    async def test_a_dead_grant_asks_the_user_to_sign_in_without_a_retry(self) -> None:
        tool = self._posthog_tool(
            AsyncMock(side_effect=mcp_errors.McpToolResultError(self.REJECTION))
        )
        dead = MCPAuthorizationRequiredError("posthog")
        reconnect = AsyncMock()

        wrapped = wrap_tool_with_null_filter(
            tool,
            on_connection_error=MagicMock(),
            reconnect_and_retry=reconnect,
            result_auth_error_codes=("INVALID_API_KEY",),
            renew_rejected_grant=AsyncMock(side_effect=dead),
        )
        with pytest.raises(errors.IntegrationNotConnectedError) as raised:
            await wrapped._arun()

        reconnect.assert_not_awaited()
        assert (
            raised.value.why == f"The MCP server rejected the stored credentials: {self.REJECTION}"
        )
        assert raised.value.__cause__ is dead

    @pytest.mark.regression
    async def test_a_renewal_that_failed_but_kept_the_grant_returns_the_result_not_a_sign_in(
        self,
    ) -> None:
        tool = self._posthog_tool(
            AsyncMock(side_effect=mcp_errors.McpToolResultError(self.REJECTION))
        )
        reconnect = AsyncMock()

        wrapped = wrap_tool_with_null_filter(
            tool,
            on_connection_error=MagicMock(),
            reconnect_and_retry=reconnect,
            result_auth_error_codes=("INVALID_API_KEY",),
            renew_rejected_grant=AsyncMock(return_value=False),
        )

        assert await wrapped._arun() == self.REJECTION
        reconnect.assert_not_awaited()

    @pytest.mark.regression
    async def test_a_declared_rejection_after_a_plain_reconnect_renews_the_grant_before_giving_up(
        self,
    ) -> None:
        tool = self._posthog_tool(AsyncMock(side_effect=Exception("connection closed")))
        reconnect = AsyncMock(
            side_effect=[mcp_errors.McpToolResultError(self.REJECTION), "schema: events"]
        )
        renew = AsyncMock(return_value=True)

        wrapped = wrap_tool_with_null_filter(
            tool,
            on_connection_error=MagicMock(),
            reconnect_and_retry=reconnect,
            result_auth_error_codes=("INVALID_API_KEY",),
            renew_rejected_grant=renew,
        )

        assert await wrapped._arun(table="events") == "schema: events"
        renew.assert_awaited_once_with()
        assert [c.args for c in reconnect.await_args_list] == [(tool.name, {"table": "events"})] * 2

    @pytest.mark.regression
    async def test_a_dead_grant_found_after_a_plain_reconnect_asks_sign_in_with_the_rejection(
        self,
    ) -> None:
        tool = self._posthog_tool(AsyncMock(side_effect=Exception("connection closed")))
        reconnect = AsyncMock(side_effect=mcp_errors.McpToolResultError(self.REJECTION))

        wrapped = wrap_tool_with_null_filter(
            tool,
            on_connection_error=MagicMock(),
            reconnect_and_retry=reconnect,
            result_auth_error_codes=("INVALID_API_KEY",),
            renew_rejected_grant=AsyncMock(side_effect=MCPAuthorizationRequiredError("posthog")),
        )
        with pytest.raises(errors.IntegrationNotConnectedError) as raised:
            await wrapped._arun()

        assert reconnect.await_count == 1
        assert (
            raised.value.why == f"The MCP server rejected the stored credentials: {self.REJECTION}"
        )

    @pytest.mark.regression
    async def test_a_declared_rejection_surviving_the_renewal_after_a_plain_reconnect_asks_sign_in(
        self,
    ) -> None:
        tool = self._posthog_tool(AsyncMock(side_effect=Exception("connection closed")))
        reconnect = AsyncMock(side_effect=mcp_errors.McpToolResultError(self.REJECTION))
        renew = AsyncMock(return_value=True)

        wrapped = wrap_tool_with_null_filter(
            tool,
            on_connection_error=MagicMock(),
            reconnect_and_retry=reconnect,
            result_auth_error_codes=("INVALID_API_KEY",),
            renew_rejected_grant=renew,
        )
        with pytest.raises(errors.IntegrationNotConnectedError) as raised:
            await wrapped._arun()

        renew.assert_awaited_once_with()
        assert reconnect.await_count == 2
        assert (
            raised.value.why == f"The MCP server rejected the stored credentials: {self.REJECTION}"
        )

    @pytest.mark.regression
    async def test_an_unavailable_renewal_lock_keeps_the_grant_and_returns_the_result(self) -> None:
        tool = self._posthog_tool(
            AsyncMock(side_effect=mcp_errors.McpToolResultError(self.REJECTION))
        )

        wrapped = wrap_tool_with_null_filter(
            tool,
            on_connection_error=MagicMock(),
            reconnect_and_retry=AsyncMock(),
            result_auth_error_codes=("INVALID_API_KEY",),
            renew_rejected_grant=AsyncMock(
                side_effect=mcp_errors.OAuthGrantLockUnavailableError("posthog")
            ),
        )

        assert await wrapped._arun() == self.REJECTION

    @pytest.mark.regression
    async def test_the_session_a_rejecting_reconnect_opened_is_evicted_before_the_renewal(
        self,
    ) -> None:
        tool = self._posthog_tool(AsyncMock(side_effect=Exception("connection closed")))
        evict = MagicMock()
        reconnect = AsyncMock(
            side_effect=[mcp_errors.McpToolResultError(self.REJECTION), "schema: events"]
        )

        wrapped = wrap_tool_with_null_filter(
            tool,
            on_connection_error=evict,
            reconnect_and_retry=reconnect,
            result_auth_error_codes=("INVALID_API_KEY",),
            renew_rejected_grant=AsyncMock(return_value=True),
        )
        await wrapped._arun()

        assert evict.call_count == 2

    @pytest.mark.regression
    async def test_a_reconnect_after_a_connection_error_still_reads_declared_codes(self) -> None:
        tool = self._posthog_tool(AsyncMock(side_effect=Exception("connection closed")))
        reconnect = AsyncMock(side_effect=mcp_errors.McpToolResultError(self.REJECTION))

        wrapped = wrap_tool_with_null_filter(
            tool,
            on_connection_error=MagicMock(),
            reconnect_and_retry=reconnect,
            result_auth_error_codes=("INVALID_API_KEY",),
        )
        with pytest.raises(errors.IntegrationNotConnectedError) as raised:
            await wrapped._arun()

        assert raised.value.integration_id == "posthog"

    async def test_the_same_text_from_an_integration_that_declares_no_code_is_just_a_result(
        self,
    ) -> None:
        tool = _make_tool(arun=AsyncMock(side_effect=mcp_errors.McpToolResultError(self.REJECTION)))
        tool.metadata = {"integration_id": "resend"}
        renew = AsyncMock()

        wrapped = wrap_tool_with_null_filter(
            tool, reconnect_and_retry=AsyncMock(), renew_rejected_grant=renew
        )

        assert await wrapped._arun() == self.REJECTION
        renew.assert_not_awaited()


# ---------------------------------------------------------------------------
# wrap_tools_with_null_filter
# ---------------------------------------------------------------------------


class TestWrapToolsWithNullFilter:
    """Tests for wrap_tools_with_null_filter — batch wrapper."""

    async def test_wraps_all_tools(self) -> None:
        tools = [_make_tool(name=f"tool_{i}") for i in range(3)]
        result = wrap_tools_with_null_filter(tools)
        assert len(result) == 3

    async def test_empty_list(self) -> None:
        result = wrap_tools_with_null_filter([])
        assert result == []

    async def test_callback_propagated_to_all(self) -> None:
        callback = MagicMock()
        tools = [
            _make_tool(name="t1", arun=AsyncMock(side_effect=Exception("timeout"))),
            _make_tool(name="t2", arun=AsyncMock(side_effect=Exception("timeout"))),
        ]
        wrapped = wrap_tools_with_null_filter(tools, on_connection_error=callback)

        await wrapped[0]._arun()
        await wrapped[1]._arun()

        assert callback.call_count == 2


# ---------------------------------------------------------------------------
# _CONNECTION_ERROR_PATTERNS sanity check
# ---------------------------------------------------------------------------


class TestConnectionErrorPatterns:
    """Verify the constant tuple is non-empty and contains expected entries."""

    def test_is_non_empty_tuple(self) -> None:
        assert isinstance(_CONNECTION_ERROR_PATTERNS, tuple)
        assert len(_CONNECTION_ERROR_PATTERNS) > 0

    def test_all_entries_are_lowercase(self) -> None:
        for pattern in _CONNECTION_ERROR_PATTERNS:
            assert pattern == pattern.lower(), f"Pattern not lowercase: {pattern}"

    @pytest.mark.parametrize(
        "expected",
        ["timeout", "connection refused", "ssl", "broken pipe", "eof error"],
    )
    def test_contains_key_patterns(self, expected: str) -> None:
        assert expected in _CONNECTION_ERROR_PATTERNS


class TestGaiaToolNames:
    def test_a_name_another_server_exposes_is_prefixed(self) -> None:
        assert gaia_tool_names("PostHog", ["search", "query"], (), {"search"}) == {
            "search": "posthog_search",
            "query": "query",
        }

    def test_a_gaia_reserved_name_is_prefixed_without_any_other_server(self) -> None:
        assert gaia_tool_names("Dodo Payments", ["execute"], {"execute"}, ()) == {
            "execute": "dodo_payments_execute"
        }

    def test_an_unshared_unreserved_name_is_kept(self) -> None:
        assert gaia_tool_names("PostHog", ["query"], {"execute"}, {"search"}) == {"query": "query"}

    def test_a_prefixed_name_never_takes_a_name_the_server_already_uses(self) -> None:
        assert gaia_tool_names("PostHog", ["search", "posthog_search"], (), {"search"}) == {
            "search": "posthog_search_2",
            "posthog_search": "posthog_search",
        }

    def test_a_prefixed_name_never_takes_a_name_just_given_to_another_tool(self) -> None:
        names = gaia_tool_names("src", ["a", "src_a", "a_2"], (), {"a", "a_2"})

        assert names == {"a": "src_a_2", "src_a": "src_a", "a_2": "src_a_2_2"}


class TestSourcePrefixedToolName:
    def test_prefixes_the_source_slug(self) -> None:
        assert source_prefixed_tool_name("Dodo Payments", "execute", ()) == "dodo_payments_execute"

    def test_keeps_only_function_name_safe_characters(self) -> None:
        assert source_prefixed_tool_name("  Acme-CRM (v2)! ", "read", ()) == "acme_crm_v2_read"

    def test_a_source_with_no_ascii_word_characters_gets_the_generic_prefix(self) -> None:
        assert source_prefixed_tool_name("支付", "execute", ()) == "mcp_execute"

    def test_a_long_source_is_cut_to_exactly_the_provider_function_name_limit(self) -> None:
        name = source_prefixed_tool_name("a" * 100, "execute", ())

        assert len(name) == MCP_TOOL_NAME_MAX_CHARS
        assert name.endswith("a_execute")

    def test_a_cut_that_lands_on_a_separator_leaves_no_double_separator(self) -> None:
        # 56 prefix chars fit beside "_execute"; the 56th is the separator before "b".
        name = source_prefixed_tool_name("a" * 55 + " b", "execute", ())

        assert name == "a" * 55 + "_execute"

    def test_a_taken_name_gets_the_first_free_numeric_suffix(self) -> None:
        taken = {"dodo_payments_execute", "dodo_payments_execute_2"}

        assert source_prefixed_tool_name("Dodo Payments", "execute", taken) == (
            "dodo_payments_execute_3"
        )

    def test_a_suffixed_name_still_fits_the_provider_function_name_limit(self) -> None:
        first = source_prefixed_tool_name("a" * 100, "execute", ())

        second = source_prefixed_tool_name("a" * 100, "execute", {first})

        assert len(second) == MCP_TOOL_NAME_MAX_CHARS
        assert second.endswith("a_execute_2")
