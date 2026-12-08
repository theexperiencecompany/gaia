"""Unit tests for app.agents.tools.integration_tool."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.runnables import RunnableConfig
import pytest

from app.agents.tools.integration_tool import connect_integration
from app.constants.integrations import ConnectMode
from app.db.repositories.user_integrations import user_integration_repository
from app.schemas.integrations.responses import MyIntegrationsResponse

# ---------------------------------------------------------------------------
# Module-level patch for rate limiting
# ---------------------------------------------------------------------------
_rl_patch = patch(
    "app.decorators.rate_limiting.tiered_limiter.check_and_increment",
    new_callable=AsyncMock,
    return_value={},
)
_rl_patch.start()

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

FAKE_USER_ID = "507f1f77bcf86cd799439011"
MODULE = "app.agents.tools.integration_tool"


def _cfg(user_id: str = FAKE_USER_ID) -> RunnableConfig:
    return {"configurable": {"user_id": user_id}}


def _cfg_no_user() -> RunnableConfig:
    return {"configurable": {}}


def _writer() -> MagicMock:
    return MagicMock()


def _make_integration(
    integration_id: str = "gmail",
    name: str = "Gmail",
    available: bool = True,
    short_name: str = "",
    description: str = "Email",
    category: str = "email",
) -> MagicMock:
    """Create a mock OAuthIntegration with one connection (no Composio account list)."""
    mock = MagicMock()
    mock.composio_config = None
    mock.id = integration_id
    mock.name = name
    mock.available = available
    mock.short_name = short_name
    mock.description = description
    mock.category = category
    return mock


# ---------------------------------------------------------------------------
# Tests: connect_integration
# ---------------------------------------------------------------------------


class TestConnectIntegration:
    @pytest.fixture(autouse=True)
    def _never_expired(self) -> Iterator[None]:
        """Pin the stored status to never-expired since these tests cover the tool's own behaviour, not the expired wording (see test_integration_checker.py)."""
        with (
            patch.object(user_integration_repository, "is_expired", AsyncMock(return_value=False)),
            # An id outside the catalog is not a custom server this user added.
            patch.object(user_integration_repository, "exists", AsyncMock(return_value=False)),
            patch(
                "app.services.integrations.connect_by_name.get_my_integrations_snapshot",
                AsyncMock(return_value=MyIntegrationsResponse(integrations=[], total=0)),
            ),
            patch(
                "app.services.integrations.connect_by_name.find_toolkit",
                AsyncMock(return_value=None),
            ),
        ):
            yield

    @patch(f"{MODULE}.current_stream_writer")
    @patch(
        "app.services.integrations.connect_steps.check_integration_status",
        new_callable=AsyncMock,
        return_value=False,
    )
    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [_make_integration("gmail", "Gmail", short_name="gmail")],
    )
    async def test_initiates_connection(self, mock_check: AsyncMock, mock_gsw: MagicMock) -> None:
        w = _writer()
        mock_gsw.return_value = w

        # The card and the copy that promises it now live together in
        # request_integration_connection, so the writer to watch is that
        # module's — and a source category has to exist for a card to be sent.
        with (
            patch(
                "app.services.integrations.integration_checker.current_stream_writer",
                return_value=w,
            ),
            patch(
                "app.services.integrations.integration_checker.get_config",
                return_value={"configurable": {"source_category": "ui"}},
            ),
        ):
            result = await connect_integration.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
                config=_cfg(), integration_ids=["gmail"]
            )
        assert "needs to be connected" in result
        integration_calls = [
            c for c in w.call_args_list if "integration_connection_required" in c[0][0]
        ]
        assert len(integration_calls) == 1

    @patch(f"{MODULE}.current_stream_writer")
    @patch(
        "app.services.integrations.connect_steps.check_integration_status",
        new_callable=AsyncMock,
        return_value=False,
    )
    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [_make_integration("gmail", "Gmail", short_name="gmail")],
    )
    async def test_bot_context_includes_connect_url(
        self, mock_check: AsyncMock, mock_gsw: MagicMock
    ) -> None:
        """On a bot platform the agent reply must carry the connect URL inline."""
        mock_gsw.return_value = _writer()

        with (
            patch(
                "app.services.integrations.integration_checker.get_config",
                return_value={"configurable": {"source_category": "bot"}},
            ),
            patch(
                "app.services.integrations.integration_checker.current_stream_writer",
                return_value=_writer(),
            ),
            patch(
                "app.services.integrations.integration_checker.build_connect_link_url",
                new=AsyncMock(return_value="https://app.example.com/connect/test-token"),
            ),
        ):
            result = await connect_integration.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
                config=_cfg(), integration_ids=["gmail"]
            )

        # Bot platforms get the minted login-free connect link inline (verbatim).
        assert "https://app.example.com/connect/test-token" in result

    @patch(f"{MODULE}.current_stream_writer")
    @patch(
        "app.services.integrations.connect_steps.check_integration_status",
        new_callable=AsyncMock,
        return_value=False,
    )
    @pytest.mark.regression
    async def test_mcp_reconnect_on_a_chat_app_returns_the_login_free_connect_link(
        self, mock_check: AsyncMock, mock_gsw: MagicMock
    ) -> None:
        """A chat-app user gets the one-hour connect link to relay, never the 10-minute provider URL."""
        mock_gsw.return_value = _writer()
        auth_url = "https://mcp.example.com/authorize?state=xyz"
        connect_url = "https://heygaia.io/connect/abc123"

        with (
            patch(
                "app.services.integrations.integration_checker.get_config",
                return_value={"configurable": {"source_category": "bot"}},
            ),
            patch(
                "app.services.integrations.integration_checker.current_stream_writer",
                return_value=_writer(),
            ),
            patch(
                "app.services.integrations.integration_checker.get_mcp_client",
                new=AsyncMock(return_value=MagicMock()),
            ),
            patch(
                "app.services.integrations.integration_checker.build_oauth_auth_url",
                new=AsyncMock(return_value=auth_url),
            ),
            patch(
                "app.services.integrations.integration_checker.build_connect_link_url",
                new=AsyncMock(return_value=connect_url),
            ),
        ):
            result = await connect_integration.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
                config=_cfg(), integration_ids=["posthog"], mode=ConnectMode.RECONNECT
            )

        assert connect_url in result
        assert auth_url not in result

    @patch(f"{MODULE}.current_stream_writer")
    @patch(
        "app.services.integrations.connect_steps.check_integration_status",
        new_callable=AsyncMock,
        return_value=False,
    )
    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [_make_integration("gmail", "Gmail", short_name="gmail")],
    )
    async def test_the_connect_request_carries_this_integration_and_user(
        self, mock_check: AsyncMock, mock_gsw: MagicMock
    ) -> None:
        """Minting for the wrong user hands one person another's connect flow, and losing the name leaves the agent telling the user "None" needs connecting."""
        mock_gsw.return_value = _writer()

        async def _link(user_id: str, integration_id: str, account_id: str | None) -> str | None:
            if (user_id, integration_id, account_id) == (FAKE_USER_ID, "gmail", None):
                return "https://app.example.com/connect/for-this-user"
            return None

        with (
            patch(
                "app.services.integrations.integration_checker.get_config",
                return_value={"configurable": {"source_category": "bot"}},
            ),
            patch(
                "app.services.integrations.integration_checker.current_stream_writer",
                return_value=_writer(),
            ),
            patch(
                "app.services.integrations.integration_checker.build_connect_link_url",
                new=AsyncMock(side_effect=_link),
            ),
        ):
            result = await connect_integration.ainvoke(
                {"integration_ids": ["gmail"]}, config=_cfg()
            )

        assert "https://app.example.com/connect/for-this-user" in result
        assert result.startswith("Gmail needs to be connected")

    @patch(f"{MODULE}.current_stream_writer")
    @patch(
        "app.services.integrations.connect_steps.check_integration_status",
        new_callable=AsyncMock,
        return_value=False,
    )
    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [_make_integration("gmail", "Gmail", short_name="gmail")],
    )
    async def test_ui_context_points_to_card_without_url(
        self, mock_check: AsyncMock, mock_gsw: MagicMock
    ) -> None:
        """On UI the reply points at the rendered card, never a raw URL."""
        mock_gsw.return_value = _writer()

        with (
            patch(
                "app.services.integrations.integration_checker.get_config",
                return_value={"configurable": {"source_category": "ui"}},
            ),
            patch(
                "app.services.integrations.integration_checker.current_stream_writer",
                return_value=_writer(),
            ),
        ):
            result = await connect_integration.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
                config=_cfg(), integration_ids=["gmail"]
            )

        assert "http" not in result
        assert "card" in result.lower()

    @patch(f"{MODULE}.current_stream_writer")
    @patch(
        "app.services.integrations.connect_steps.check_integration_status",
        new_callable=AsyncMock,
        return_value=True,
    )
    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [_make_integration("gmail", "Gmail", short_name="gmail")],
    )
    async def test_already_connected(self, mock_check: AsyncMock, mock_gsw: MagicMock) -> None:
        mock_gsw.return_value = _writer()

        result = await connect_integration.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
            config=_cfg(), integration_ids=["gmail"]
        )
        assert result == "✅ Gmail is already connected!"

    @pytest.mark.regression
    @patch(f"{MODULE}.current_stream_writer")
    @patch(
        "app.services.integrations.connect_steps.check_integration_status",
        new_callable=AsyncMock,
        return_value=True,
    )
    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [_make_integration("posthog", "PostHog", short_name="posthog")],
    )
    async def test_reconnect_mode_bypasses_connected_status_and_renders_reconnect_card(
        self, mock_check: AsyncMock, mock_gsw: MagicMock
    ) -> None:
        writer = _writer()
        mock_gsw.return_value = writer

        with (
            patch(
                "app.services.integrations.integration_checker.get_config",
                return_value={"configurable": {"source_category": "ui"}},
            ),
            patch(
                "app.services.integrations.integration_checker.current_stream_writer",
                return_value=writer,
            ),
        ):
            result = await connect_integration.ainvoke(
                {"integration_ids": ["posthog"], "mode": "reconnect"}, config=_cfg()
            )

        assert "reconnect button" in result
        mock_check.assert_not_awaited()
        card = next(
            call.args[0]["integration_connection_required"]
            for call in writer.call_args_list
            if "integration_connection_required" in call.args[0]
        )
        assert card["integration_id"] == "posthog"
        assert card["expired"] is True

    @pytest.mark.regression
    @patch(f"{MODULE}.current_stream_writer")
    @patch(
        "app.services.integrations.connect_steps.check_integration_status", new_callable=AsyncMock
    )
    @patch(f"{MODULE}.request_integration_connection", new_callable=AsyncMock)
    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [
            _make_integration("gmail", "Gmail", short_name="gmail"),
            _make_integration("posthog", "PostHog", short_name="posthog"),
        ],
    )
    async def test_connected_first_does_not_skip_the_rest(
        self, mock_request: AsyncMock, mock_check: AsyncMock, mock_gsw: MagicMock
    ) -> None:
        """Skipping one integration continues the loop instead of ending it."""
        mock_gsw.return_value = _writer()
        mock_check.side_effect = lambda iid, _uid: iid == "gmail"
        mock_request.return_value = "connect posthog"

        result = await connect_integration.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
            config=_cfg(), integration_ids=["gmail", "posthog"]
        )

        assert "already connected" in result
        mock_check.assert_any_call("gmail", FAKE_USER_ID)
        mock_request.assert_awaited_once_with(
            "posthog", "PostHog", FAKE_USER_ID, mode="connect", account=None
        )

    @pytest.mark.regression
    @patch(f"{MODULE}.current_stream_writer")
    @patch(
        "app.services.integrations.connect_steps.check_integration_status", new_callable=AsyncMock
    )
    @patch(f"{MODULE}.request_integration_connection", new_callable=AsyncMock)
    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [_make_integration("gmail", "Gmail", short_name="gmail")],
    )
    async def test_unknown_id_does_not_skip_the_rest(
        self, mock_request: AsyncMock, mock_check: AsyncMock, mock_gsw: MagicMock
    ) -> None:
        mock_gsw.return_value = _writer()
        mock_check.return_value = False
        mock_request.return_value = "connect gmail"

        result = await connect_integration.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
            config=_cfg(), integration_ids=["nope", "gmail"]
        )

        assert "matched 'nope'" in result
        mock_check.assert_awaited_once_with("gmail", FAKE_USER_ID)
        mock_request.assert_awaited_once_with(
            "gmail", "Gmail", FAKE_USER_ID, mode="connect", account=None
        )

    @patch(f"{MODULE}.current_stream_writer")
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_not_found(self, mock_gsw: MagicMock) -> None:
        mock_gsw.return_value = _writer()

        result = await connect_integration.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
            config=_cfg(), integration_ids=["nonexistent"]
        )
        assert "matched 'nonexistent'" in result

    @patch(f"{MODULE}.current_stream_writer")
    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [_make_integration("gmail", "Gmail", available=False)],
    )
    async def test_unavailable(self, mock_gsw: MagicMock) -> None:
        mock_gsw.return_value = _writer()

        result = await connect_integration.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
            config=_cfg(), integration_ids=["gmail"]
        )
        assert "not available yet" in result

    async def test_no_user_id(self) -> None:
        with pytest.raises(ValueError, match="User ID"):
            await connect_integration.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
                config=_cfg_no_user(), integration_ids=["gmail"]
            )

    @patch(f"{MODULE}.current_stream_writer")
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_empty_list(self, mock_gsw: MagicMock) -> None:
        mock_gsw.return_value = _writer()

        result = await connect_integration.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
            config=_cfg(), integration_ids=[]
        )
        assert result == "No integrations to connect."

    @patch(f"{MODULE}.current_stream_writer")
    @patch(
        "app.services.integrations.connect_steps.check_integration_status",
        new_callable=AsyncMock,
        side_effect=RuntimeError("err"),
    )
    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [_make_integration("gmail", "Gmail", short_name="gmail")],
    )
    async def test_service_error_propagates(
        self, mock_check: AsyncMock, mock_gsw: MagicMock
    ) -> None:
        mock_gsw.return_value = _writer()

        with pytest.raises(RuntimeError, match="err"):
            await connect_integration.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
                config=_cfg(), integration_ids=["gmail"]
            )
