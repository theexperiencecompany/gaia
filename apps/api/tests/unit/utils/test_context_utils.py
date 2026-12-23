"""Unit tests for context_utils: execute_tool, fetch_all_providers, resolve_providers."""

from concurrent.futures import TimeoutError as FuturesTimeout
from datetime import UTC, datetime, timedelta
import json
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic import BaseModel
import pytest

from app.models.agent_config import ComposioAccountSelection
from app.models.integration_models import UserToolNamespaces
from app.services.composio.account_scope import PIN_ACCOUNT_MODIFIER, account_scope
from app.utils.context_utils import execute_tool, fetch_all_providers, resolve_providers
from tests.helpers import at

# Patch targets — these are lazy (inline) imports inside the production code,
# so we patch at the *source* module, not at app.utils.context_utils.
_COMPOSIO_SERVICE_PATCH = "app.services.composio.composio_service.get_composio_service"
_NAMESPACES_PATCH = (
    "app.services.integrations.integration_service.get_user_available_tool_namespaces"
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _SampleOutputModel(BaseModel):
    name: str
    count: int


class _DatedOutputModel(BaseModel):
    """Model with a datetime field — the python/json dump modes differ on it."""

    name: str
    run_at: datetime


class _StrictOutputModel(BaseModel):
    """Model whose fields don't match typical tool output — triggers validation failure."""

    required_field: int
    another_required: str


def _make_composio_service(result: dict[str, Any]) -> MagicMock:
    """Build a mock ComposioService whose tools.execute returns *result*."""
    service = MagicMock()
    service.composio.tools.execute.return_value = result
    return service


# ---------------------------------------------------------------------------
# execute_tool
# ---------------------------------------------------------------------------


class TestExecuteTool:
    """Tests for execute_tool (sync, calls Composio service)."""

    @patch(_COMPOSIO_SERVICE_PATCH)
    def test_successful_execution_returns_data(self, mock_get_service: MagicMock) -> None:
        mock_get_service.return_value = _make_composio_service(
            {"successful": True, "data": {"emails": [1, 2, 3]}}
        )

        result = execute_tool("GMAIL_FETCH_MESSAGES", {"limit": 10}, "user_123")

        assert result == {"emails": [1, 2, 3]}
        mock_get_service.return_value.composio.tools.execute.assert_called_once_with(
            slug="GMAIL_FETCH_MESSAGES",
            arguments={"limit": 10},
            user_id="user_123",
            dangerously_skip_version_check=True,
            modifiers=[PIN_ACCOUNT_MODIFIER],
        )

    @patch(_COMPOSIO_SERVICE_PATCH)
    def test_a_call_inside_a_custom_tool_runs_as_the_scoped_account(
        self, mock_get_service: MagicMock
    ) -> None:
        # A custom tool scoped to a second account calls native tools through here;
        # left unpinned, Composio would pick one of the user's accounts itself.
        mock_get_service.return_value = _make_composio_service({"successful": True, "data": {}})
        work = ComposioAccountSelection(toolkit="github", connected_account_id="ca_work")

        with account_scope(work):
            execute_tool("GITHUB_LIST_ISSUES", {}, "user_123")
            modifiers = mock_get_service.return_value.composio.tools.execute.call_args.kwargs[
                "modifiers"
            ]
            params = {"user_id": "user_123", "arguments": {}}
            for modifier in modifiers:
                params = modifier.apply("github", "GITHUB_LIST_ISSUES", params, "before_execute")

        assert params["connected_account_id"] == "ca_work"

    @patch(_COMPOSIO_SERVICE_PATCH)
    def test_unsuccessful_execution_raises_with_error_message(
        self, mock_get_service: MagicMock
    ) -> None:
        mock_get_service.return_value = _make_composio_service(
            {"successful": False, "error": "Auth token expired"}
        )

        with pytest.raises(Exception, match="Auth token expired"):
            execute_tool("GMAIL_FETCH_MESSAGES", {}, "user_123")

    @patch(_COMPOSIO_SERVICE_PATCH)
    def test_unsuccessful_execution_raises_fallback_message_when_no_error_key(
        self, mock_get_service: MagicMock
    ) -> None:
        mock_get_service.return_value = _make_composio_service({"successful": False})

        with pytest.raises(Exception, match="GMAIL_FETCH_MESSAGES failed"):
            execute_tool("GMAIL_FETCH_MESSAGES", {}, "user_123")

    @patch(_COMPOSIO_SERVICE_PATCH)
    def test_with_output_model_validation_succeeds(self, mock_get_service: MagicMock) -> None:
        mock_get_service.return_value = _make_composio_service(
            {"successful": True, "data": {"name": "Test", "count": 42}}
        )

        result = execute_tool("SOME_TOOL", {}, "user_123", output_model=_SampleOutputModel)

        assert result == {"name": "Test", "count": 42}

    @patch(_COMPOSIO_SERVICE_PATCH)
    @pytest.mark.regression
    def test_output_model_datetimes_come_back_json_safe(self, mock_get_service: MagicMock) -> None:
        """A validated datetime must serialize as an ISO string, not the object json.dumps can't encode."""
        run_at = datetime.now(UTC) + timedelta(hours=1)
        mock_get_service.return_value = _make_composio_service(
            {"successful": True, "data": {"name": "Job", "run_at": run_at}}
        )

        result = execute_tool("SOME_TOOL", {}, "user_123", output_model=_DatedOutputModel)

        json.dumps(result)
        assert isinstance(at(result, "run_at"), str)
        # Pydantic's JSON mode renders UTC with a Z suffix; parse it back to
        # compare instants rather than pin one spelling.
        assert datetime.fromisoformat(at(result, "run_at").replace("Z", "+00:00")) == run_at

    @patch(_COMPOSIO_SERVICE_PATCH)
    def test_with_output_model_validation_fails_returns_raw_data(
        self, mock_get_service: MagicMock
    ) -> None:
        raw_data = {"unexpected_field": "hello"}
        mock_get_service.return_value = _make_composio_service(
            {"successful": True, "data": raw_data}
        )

        result = execute_tool("SOME_TOOL", {}, "user_123", output_model=_StrictOutputModel)

        # Should return raw data when validation fails
        assert result == raw_data

    @patch(_COMPOSIO_SERVICE_PATCH)
    def test_without_output_model_returns_raw_data(self, mock_get_service: MagicMock) -> None:
        raw_data = {"arbitrary": "structure", "nested": {"deep": True}}
        mock_get_service.return_value = _make_composio_service(
            {"successful": True, "data": raw_data}
        )

        result = execute_tool("ANY_TOOL", {"x": 1}, "user_456")

        assert result == raw_data

    @patch(_COMPOSIO_SERVICE_PATCH)
    def test_empty_params_accepted(self, mock_get_service: MagicMock) -> None:
        mock_get_service.return_value = _make_composio_service({"successful": True, "data": {}})

        result = execute_tool("TOOL", {}, "user_1")

        assert result == {}

    @patch(_COMPOSIO_SERVICE_PATCH)
    def test_unsuccessful_with_error_none(self, mock_get_service: MagicMock) -> None:
        """When error key exists but is None, fallback message should be used."""
        mock_get_service.return_value = _make_composio_service({"successful": False, "error": None})

        with pytest.raises(Exception, match="MY_TOOL failed"):
            execute_tool("MY_TOOL", {}, "user_1")

    @patch(_COMPOSIO_SERVICE_PATCH)
    def test_unsuccessful_with_empty_string_error(self, mock_get_service: MagicMock) -> None:
        """When error is empty string, fallback message should be used."""
        mock_get_service.return_value = _make_composio_service({"successful": False, "error": ""})

        with pytest.raises(Exception, match="EMPTY_ERR_TOOL failed"):
            execute_tool("EMPTY_ERR_TOOL", {}, "user_1")


# ---------------------------------------------------------------------------
# fetch_all_providers
# ---------------------------------------------------------------------------


class TestFetchAllProviders:
    """Tests for fetch_all_providers (parallel execution with ThreadPoolExecutor)."""

    @patch("app.utils.context_utils.execute_tool")
    def test_all_providers_succeed(self, mock_execute: MagicMock) -> None:
        mock_execute.side_effect = lambda slug, params, uid: {"provider_data": slug}

        provider_tools = {
            "gmail": "GMAIL_GATHER",
            "calendar": "CALENDAR_GATHER",
        }

        result = fetch_all_providers(["gmail", "calendar"], provider_tools, "user_1")

        assert "gmail" in result
        assert "calendar" in result
        assert result["gmail"] == {"provider_data": "GMAIL_GATHER"}
        assert result["calendar"] == {"provider_data": "CALENDAR_GATHER"}

    @patch("app.utils.context_utils.execute_tool")
    def test_some_providers_fail(self, mock_execute: MagicMock) -> None:
        def side_effect(slug: str, params: dict, uid: str) -> dict:
            if slug == "FAIL_GATHER":
                raise Exception("Provider down")
            return {"ok": True}

        mock_execute.side_effect = side_effect

        provider_tools = {
            "good": "GOOD_GATHER",
            "bad": "FAIL_GATHER",
        }

        result = fetch_all_providers(["good", "bad"], provider_tools, "user_1")

        assert "good" in result
        assert result["good"] == {"ok": True}
        assert "bad" not in result

    def test_timeout_on_one_provider_skipped(self) -> None:
        """A provider that exceeds the timeout should be skipped."""

        class _ImmediateFuture:
            """Future stub that returns a canned value or raises a timeout.

            Drives fetch_all_providers' timeout branch without real threads or
            sleeping — the timeout decision lives in future.result(timeout=...).
            """

            def __init__(self, outcome: tuple[str, dict[str, Any] | None] | type[FuturesTimeout]):
                self._outcome = outcome

            def result(self, timeout: float | None = None) -> tuple[str, dict[str, Any] | None]:
                if self._outcome is FuturesTimeout:
                    raise FuturesTimeout()
                return cast("tuple[str, dict[str, Any] | None]", self._outcome)

        def fake_submit(fn: Any, provider: str) -> _ImmediateFuture:
            if provider == "slow_provider":
                return _ImmediateFuture(FuturesTimeout)
            return _ImmediateFuture(("fast_provider", {"fast": True}))

        provider_tools = {
            "fast_provider": "FAST_GATHER",
            "slow_provider": "SLOW_GATHER",
        }

        with patch(
            "app.utils.context_utils._CONTEXT_EXECUTOR.submit",
            side_effect=fake_submit,
        ):
            result = fetch_all_providers(
                ["fast_provider", "slow_provider"], provider_tools, "user_1"
            )

        assert "fast_provider" in result
        assert result["fast_provider"] == {"fast": True}
        # The slow provider should be skipped due to timeout
        assert "slow_provider" not in result

    @patch("app.utils.context_utils.execute_tool")
    def test_empty_providers_list(self, mock_execute: MagicMock) -> None:
        result = fetch_all_providers([], {}, "user_1")

        assert result == {}
        mock_execute.assert_not_called()

    @patch("app.utils.context_utils.execute_tool")
    def test_all_providers_fail(self, mock_execute: MagicMock) -> None:
        mock_execute.side_effect = Exception("All broken")

        provider_tools = {
            "a": "A_GATHER",
            "b": "B_GATHER",
        }

        result = fetch_all_providers(["a", "b"], provider_tools, "user_1")

        assert result == {}

    @patch("app.utils.context_utils.execute_tool")
    def test_provider_returning_none_data_excluded(self, mock_execute: MagicMock) -> None:
        """fetch_one returns (provider, None) on exception, which should be excluded."""
        call_count = 0

        def side_effect(slug: str, params: dict, uid: str) -> dict:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise Exception("First call fails")
            return {"data": "ok"}

        mock_execute.side_effect = side_effect

        provider_tools = {"p1": "P1_TOOL", "p2": "P2_TOOL"}

        result = fetch_all_providers(["p1", "p2"], provider_tools, "user_1")

        # At least one should succeed; the failed one should be absent
        successful_count = len(result)
        assert successful_count >= 1

    @patch("app.utils.context_utils.execute_tool")
    def test_single_provider_success(self, mock_execute: MagicMock) -> None:
        mock_execute.return_value = {"inbox": []}

        provider_tools = {"email": "EMAIL_GATHER"}

        result = fetch_all_providers(["email"], provider_tools, "user_1")

        assert result == {"email": {"inbox": []}}


# ---------------------------------------------------------------------------
# resolve_providers
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
class TestResolveProviders:
    """Tests for resolve_providers (async, resolves which providers to query)."""

    async def test_with_explicit_requested_list_returns_filtered(self) -> None:
        provider_tools = {
            "gmail": "GMAIL_TOOL",
            "calendar": "CALENDAR_TOOL",
            "slack": "SLACK_TOOL",
        }

        result = await resolve_providers(
            requested=["Gmail", "Slack"],
            user_id="user_1",
            provider_tools=provider_tools,
            namespace_fn=lambda slug: slug.lower(),
        )

        assert result == ["gmail", "slack"]

    async def test_with_explicit_requested_filters_out_unknown(self) -> None:
        provider_tools = {"gmail": "GMAIL_TOOL"}

        result = await resolve_providers(
            requested=["Gmail", "NotAProvider"],
            user_id="user_1",
            provider_tools=provider_tools,
            namespace_fn=lambda slug: slug.lower(),
        )

        assert result == ["gmail"]

    @patch(_NAMESPACES_PATCH, new_callable=AsyncMock, return_value=UserToolNamespaces())
    async def test_with_explicit_requested_empty_list(self, mock_namespaces: AsyncMock) -> None:
        """An empty requested list is falsy, so it should trigger auto-detect."""
        provider_tools = {"gmail": "GMAIL_TOOL"}

        result = await resolve_providers(
            requested=[],
            user_id="user_1",
            provider_tools=provider_tools,
            namespace_fn=lambda slug: slug.lower(),
        )

        # Empty list is falsy -> auto-detect -> no connected -> []
        assert result == []

    @patch(_NAMESPACES_PATCH, new_callable=AsyncMock)
    async def test_auto_detect_reads_the_namespaces_of_the_asking_user(
        self, mock_namespaces: AsyncMock
    ) -> None:
        mock_namespaces.return_value = UserToolNamespaces(namespaces={"gmail_ns"})

        await resolve_providers(
            requested=None,
            user_id="user_1",
            provider_tools={"gmail": "GMAIL_TOOL"},
            namespace_fn=lambda slug: slug.lower().replace("_tool", "_ns"),
        )

        mock_namespaces.assert_awaited_once_with("user_1")

    @patch(_NAMESPACES_PATCH, new_callable=AsyncMock)
    async def test_auto_detect_connected_found(self, mock_namespaces: AsyncMock) -> None:
        mock_namespaces.return_value = UserToolNamespaces(namespaces={"gmail_ns", "calendar_ns"})

        provider_tools = {
            "gmail": "GMAIL_TOOL",
            "calendar": "CALENDAR_TOOL",
            "slack": "SLACK_TOOL",
        }

        def namespace_fn(slug: str) -> str:
            return slug.lower().replace("_tool", "_ns")

        result = await resolve_providers(
            requested=None,
            user_id="user_1",
            provider_tools=provider_tools,
            namespace_fn=namespace_fn,
        )

        assert sorted(result) == ["calendar", "gmail"]

    @patch(_NAMESPACES_PATCH, new_callable=AsyncMock, return_value=UserToolNamespaces())
    async def test_auto_detect_no_connected_returns_empty(self, mock_namespaces: AsyncMock) -> None:
        provider_tools = {"gmail": "GMAIL_TOOL"}

        result = await resolve_providers(
            requested=None,
            user_id="user_1",
            provider_tools=provider_tools,
            namespace_fn=lambda slug: "unrelated_ns",
        )

        assert result == []

    @patch(
        _NAMESPACES_PATCH,
        new_callable=AsyncMock,
        side_effect=Exception("Service unavailable"),
    )
    async def test_auto_detect_get_namespaces_fails_returns_empty(
        self, mock_namespaces: AsyncMock
    ) -> None:
        provider_tools = {"gmail": "GMAIL_TOOL"}

        result = await resolve_providers(
            requested=None,
            user_id="user_1",
            provider_tools=provider_tools,
            namespace_fn=lambda slug: slug,
        )

        assert result == []

    @patch(
        _NAMESPACES_PATCH,
        new_callable=AsyncMock,
        return_value=UserToolNamespaces(namespaces={"completely_different_ns"}),
    )
    async def test_auto_detect_connected_but_no_match_returns_empty(
        self, mock_namespaces: AsyncMock
    ) -> None:
        """Connected namespaces exist but none match provider_tools slugs."""
        provider_tools = {"gmail": "GMAIL_TOOL"}

        result = await resolve_providers(
            requested=None,
            user_id="user_1",
            provider_tools=provider_tools,
            namespace_fn=lambda slug: "no_match_ns",
        )

        assert result == []

    async def test_requested_case_insensitive(self) -> None:
        provider_tools = {"gmail": "GMAIL_TOOL", "slack": "SLACK_TOOL"}

        result = await resolve_providers(
            requested=["GMAIL", "SLACK"],
            user_id="user_1",
            provider_tools=provider_tools,
            namespace_fn=lambda slug: slug,
        )

        assert result == ["gmail", "slack"]

    async def test_requested_all_unknown_returns_empty(self) -> None:
        provider_tools = {"gmail": "GMAIL_TOOL"}

        result = await resolve_providers(
            requested=["nonexistent", "also_missing"],
            user_id="user_1",
            provider_tools=provider_tools,
            namespace_fn=lambda slug: slug,
        )

        assert result == []

    @patch(
        _NAMESPACES_PATCH,
        new_callable=AsyncMock,
        return_value=UserToolNamespaces(namespaces={"something"}),
    )
    async def test_auto_detect_none_requested_with_empty_provider_tools(
        self, mock_namespaces: AsyncMock
    ) -> None:
        result = await resolve_providers(
            requested=None,
            user_id="user_1",
            provider_tools={},
            namespace_fn=lambda slug: slug,
        )

        assert result == []
