"""Unit tests for app.agents.tools.integration_tool."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, call, patch

from langchain_core.runnables import RunnableConfig
import pytest

from app.agents.tools.integration_tool import (
    check_integrations_status,
    connect_integration,
    list_integrations,
    suggest_integrations,
)
from app.constants.integrations import MAX_SUGGESTED_FOR_LLM, ConnectMode
from app.db.repositories.user_integrations import user_integration_repository
from app.helpers.integration_helpers import build_search_patterns
from tests.helpers import captured_wide_event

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
# Tests: build_search_patterns
# ---------------------------------------------------------------------------


class TestBuildSearchPatterns:
    def test_basic_split(self) -> None:
        result = build_search_patterns("Render deployment")
        assert "render" in result
        assert "deployment" in result

    def test_stopwords_removed(self) -> None:
        result = build_search_patterns("a tool for the web")
        assert "a" not in result
        assert "the" not in result
        assert "for" not in result
        assert "tool" in result
        assert "web" in result

    def test_short_words_removed(self) -> None:
        result = build_search_patterns("I go to school")
        # "I" (len 1) should be removed
        assert "i" not in result

    def test_empty_query(self) -> None:
        result = build_search_patterns("")
        assert result == []


# ---------------------------------------------------------------------------
# Tests: list_integrations
# ---------------------------------------------------------------------------


def _custom_doc(
    integration_id: str,
    name: str,
    description: str,
    category: str,
) -> MagicMock:
    doc = MagicMock()
    doc.integration_id = integration_id
    doc.name = name
    doc.description = description
    doc.category = category
    return doc


async def _list(config: RunnableConfig, search: str | None = None, show_card: bool = True):
    return await list_integrations.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
        config=config, search_public_query=search, show_card=show_card
    )


class TestListIntegrations:
    @patch(f"{MODULE}.integration_repository")
    @patch(f"{MODULE}.user_integration_repository")
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.check_multiple_integrations_status", new_callable=AsyncMock)
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [_make_integration("gmail", "Gmail")])
    async def test_without_show_card_the_catalogue_card_is_never_drawn(
        self,
        mock_status: AsyncMock,
        mock_gsw: MagicMock,
        mock_repo: MagicMock,
        mock_int_repo: MagicMock,
    ) -> None:
        """A connect flow that lists integrations must not put the catalogue card in chat."""
        writer = _writer()
        mock_gsw.return_value = writer
        mock_status.return_value = {"gmail": True}
        mock_repo.list_for_user = AsyncMock(return_value=[])

        result = await _list(_cfg(), show_card=False)

        assert [c["id"] for c in result["connected"]] == ["gmail"]
        writer.assert_not_called()

    @patch(f"{MODULE}.integration_repository")
    @patch(f"{MODULE}.user_integration_repository")
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.check_multiple_integrations_status", new_callable=AsyncMock)
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [_make_integration("gmail", "Gmail")])
    async def test_a_listing_that_does_not_ask_for_the_card_never_draws_it(
        self,
        mock_status: AsyncMock,
        mock_gsw: MagicMock,
        mock_repo: MagicMock,
        mock_int_repo: MagicMock,
    ) -> None:
        writer = _writer()
        mock_gsw.return_value = writer
        mock_status.return_value = {"gmail": True}
        mock_repo.list_for_user = AsyncMock(return_value=[])

        await list_integrations.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
            config=_cfg(), search_public_query=None
        )

        writer.assert_not_called()

    @patch(f"{MODULE}.integration_repository")
    @patch(f"{MODULE}.user_integration_repository")
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.check_multiple_integrations_status", new_callable=AsyncMock)
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_happy_path_empty_stamps_the_wide_event(
        self,
        mock_status: AsyncMock,
        mock_gsw: MagicMock,
        mock_repo: MagicMock,
        mock_int_repo: MagicMock,
    ) -> None:
        mock_gsw.return_value = _writer()
        mock_status.return_value = {}
        mock_repo.list_for_user = AsyncMock(return_value=[])

        async with captured_wide_event() as event:
            result = await _list(_cfg())

        assert result == {"connected": [], "available": [], "suggested": []}
        assert event["tool"] == {"name": "list_integrations", "action": "list"}

    @patch(f"{MODULE}.integration_repository")
    @patch(f"{MODULE}.user_integration_repository")
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.check_multiple_integrations_status", new_callable=AsyncMock)
    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [
            # Unavailable FIRST: a `break` (instead of `continue`) here would drop
            # every integration after it, so the exact lists below catch it.
            _make_integration("slack", "Slack", available=False),
            _make_integration("gmail", "Gmail", description="Email", category="email"),
            _make_integration("notion", "Notion", description="Notes", category="docs"),
            # Available but absent from the status map — the default must be False
            # (available), never True (connected).
            _make_integration("linear", "Linear", description="Issues", category="pm"),
        ],
    )
    async def test_platform_partition_is_exact_and_excludes_unavailable(
        self,
        mock_status: AsyncMock,
        mock_gsw: MagicMock,
        mock_repo: MagicMock,
        mock_int_repo: MagicMock,
    ) -> None:
        mock_gsw.return_value = _writer()
        mock_status.return_value = {"gmail": True, "notion": False}
        mock_repo.list_for_user = AsyncMock(return_value=[])

        result = await _list(_cfg())

        # Status is checked for exactly the available ids, for this user.
        mock_status.assert_awaited_once_with(["gmail", "notion", "linear"], FAKE_USER_ID)
        # Connected vs available is decided by status, every field is carried
        # through verbatim, the unavailable integration never appears, and the
        # status-map miss (linear) defaults to available.
        assert result["connected"] == [
            {
                "id": "gmail",
                "name": "Gmail",
                "description": "Email",
                "category": "email",
                "connected": True,
            }
        ]
        assert result["available"] == [
            {
                "id": "notion",
                "name": "Notion",
                "description": "Notes",
                "category": "docs",
                "connected": False,
            },
            {
                "id": "linear",
                "name": "Linear",
                "description": "Issues",
                "category": "pm",
                "connected": False,
            },
        ]

    @patch(f"{MODULE}.integration_repository")
    @patch(f"{MODULE}.user_integration_repository")
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.check_multiple_integrations_status", new_callable=AsyncMock)
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_custom_integrations_partition_is_exact(
        self,
        mock_status: AsyncMock,
        mock_gsw: MagicMock,
        mock_repo: MagicMock,
        mock_int_repo: MagicMock,
    ) -> None:
        mock_gsw.return_value = _writer()
        mock_status.return_value = {}
        mock_repo.list_for_user = AsyncMock(
            return_value=[MagicMock(integration_id="c1"), MagicMock(integration_id="c2")]
        )
        mock_int_repo.find_custom_by_ids = AsyncMock(
            return_value=[
                _custom_doc("c1", "Sentry", "Errors", "observability"),
                _custom_doc("c2", "Linear", "Issues", "pm"),
            ]
        )
        # c1 connected, c2 not — is_connected drives the split per-doc.
        mock_repo.is_connected = AsyncMock(side_effect=[True, False])

        result = await _list(_cfg())

        # The user's integrations are listed for this user, the custom docs are
        # fetched by their ids (order is a set, so compare as a set), and each
        # doc's connection is checked for this user by that doc's id.
        mock_repo.list_for_user.assert_awaited_once_with(FAKE_USER_ID)
        assert set(mock_int_repo.find_custom_by_ids.await_args.args[0]) == {"c1", "c2"}
        assert mock_repo.is_connected.await_args_list == [
            call(FAKE_USER_ID, "c1"),
            call(FAKE_USER_ID, "c2"),
        ]
        assert result["connected"] == [
            {
                "id": "c1",
                "name": "Sentry",
                "description": "Errors",
                "category": "observability",
                "connected": True,
            }
        ]
        assert result["available"] == [
            {
                "id": "c2",
                "name": "Linear",
                "description": "Issues",
                "category": "pm",
                "connected": False,
            }
        ]

    @patch(f"{MODULE}.integration_repository")
    @patch(f"{MODULE}.user_integration_repository")
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.check_multiple_integrations_status", new_callable=AsyncMock)
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_listed_custom_ids_are_excluded_from_public_search_exactly(
        self,
        mock_status: AsyncMock,
        mock_gsw: MagicMock,
        mock_repo: MagicMock,
        mock_int_repo: MagicMock,
    ) -> None:
        mock_gsw.return_value = _writer()
        mock_status.return_value = {}
        mock_repo.list_for_user = AsyncMock(return_value=[MagicMock(integration_id="c1")])
        mock_int_repo.find_custom_by_ids = AsyncMock(
            return_value=[_custom_doc("c1", "Sentry", "Errors", "observability")]
        )
        mock_repo.is_connected = AsyncMock(return_value=True)
        mock_int_repo.search_public = AsyncMock(return_value=[])

        await _list(_cfg(), search="monitoring")

        assert mock_int_repo.search_public.await_args.kwargs["exclude_ids"] == ["c1"]

    @patch(f"{MODULE}.integration_repository")
    @patch(f"{MODULE}.user_integration_repository")
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.check_multiple_integrations_status", new_callable=AsyncMock)
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_no_custom_integrations_skips_the_lookup(
        self,
        mock_status: AsyncMock,
        mock_gsw: MagicMock,
        mock_repo: MagicMock,
        mock_int_repo: MagicMock,
    ) -> None:
        # An empty user set must short-circuit before find_custom_by_ids runs.
        mock_gsw.return_value = _writer()
        mock_status.return_value = {}
        mock_repo.list_for_user = AsyncMock(return_value=[])
        mock_int_repo.find_custom_by_ids = AsyncMock(return_value=[])

        result = await _list(_cfg())

        assert result["connected"] == []
        assert result["available"] == []
        mock_int_repo.find_custom_by_ids.assert_not_awaited()

    @patch(f"{MODULE}.integration_repository")
    @patch(f"{MODULE}.user_integration_repository")
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.check_multiple_integrations_status", new_callable=AsyncMock)
    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [_make_integration("gmail", "Gmail"), _make_integration("notion", "Notion")],
    )
    async def test_search_streams_and_returns_exact_suggestions(
        self,
        mock_status: AsyncMock,
        mock_gsw: MagicMock,
        mock_repo: MagicMock,
        mock_int_repo: MagicMock,
    ) -> None:
        writer = _writer()
        mock_gsw.return_value = writer
        # gmail connected, notion available — both must be excluded from search.
        mock_status.return_value = {"gmail": True, "notion": False}
        mock_repo.list_for_user = AsyncMock(return_value=[])
        suggested_doc = MagicMock()
        suggested_doc.integration_id = "pub-1"
        suggested_doc.name = "Datadog"
        suggested_doc.description = "Monitoring"
        suggested_doc.category = "observability"
        suggested_doc.icon_url = "https://icons.example/dd.png"
        suggested_doc.mcp_config = MagicMock(auth_type="oauth")
        mock_int_repo.search_public = AsyncMock(return_value=[suggested_doc])

        with patch(
            f"{MODULE}.generate_integration_slug", return_value="datadog-mcp-observability"
        ) as mock_slug:
            result = await _list(_cfg(), search="monitoring")

        # The marketplace query carries the split words, the raw query, and the
        # per-LLM cap; the slug is built from the doc's own name and category.
        search_call = mock_int_repo.search_public.await_args
        assert search_call.kwargs["words"] == ["monitoring"]
        assert search_call.kwargs["query"] == "monitoring"
        assert search_call.kwargs["limit"] == MAX_SUGGESTED_FOR_LLM
        # The user's existing connected + available integrations are excluded by
        # id (a set, so compare unordered).
        assert set(search_call.kwargs["exclude_ids"]) == {"gmail", "notion"}
        mock_slug.assert_called_once_with(name="Datadog", category="observability")
        assert result["suggested"] == [
            {
                "id": "pub-1",
                "name": "Datadog",
                "description": "Monitoring",
                "category": "observability",
                "icon_url": "https://icons.example/dd.png",
                "auth_type": "oauth",
                "relevance_score": 1.0,
                "slug": "datadog-mcp-observability",
            }
        ]
        # The camelCase payload streamed to the UI mirrors it, one row, flagged.
        writer.assert_called_once_with(
            {
                "integration_list_data": {
                    "hasSuggestions": True,
                    "suggested": [
                        {
                            "id": "pub-1",
                            "name": "Datadog",
                            "description": "Monitoring",
                            "category": "observability",
                            "iconUrl": "https://icons.example/dd.png",
                            "authType": "oauth",
                            "relevanceScore": 1.0,
                            "slug": "datadog-mcp-observability",
                        }
                    ],
                }
            }
        )

    @patch(f"{MODULE}.integration_repository")
    @patch(f"{MODULE}.user_integration_repository")
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.check_multiple_integrations_status", new_callable=AsyncMock)
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_search_failure_is_non_fatal_and_warns(
        self,
        mock_status: AsyncMock,
        mock_gsw: MagicMock,
        mock_repo: MagicMock,
        mock_int_repo: MagicMock,
    ) -> None:
        writer = _writer()
        mock_gsw.return_value = writer
        mock_status.return_value = {}
        mock_repo.list_for_user = AsyncMock(return_value=[])
        mock_int_repo.search_public = AsyncMock(side_effect=RuntimeError("chroma down"))

        async with captured_wide_event() as event:
            result = await _list(_cfg(), search="monitoring")

        # The listing still succeeds with no suggestions, and the failure is
        # surfaced on the event with the real exception type.
        assert result["suggested"] == []
        writer.assert_called_once_with(
            {"integration_list_data": {"hasSuggestions": False, "suggested": []}}
        )
        (warning,) = event["warnings"]
        assert "Failed to search public integrations" in warning["msg"]
        assert warning["error_type"] == "RuntimeError"

    @patch(f"{MODULE}.current_stream_writer")
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_no_user_id(self, mock_gsw: MagicMock) -> None:
        result = await _list(_cfg_no_user())
        assert result == "Error: User ID not found in configuration."

    @patch(f"{MODULE}.current_stream_writer")
    @patch(
        f"{MODULE}.check_multiple_integrations_status",
        new_callable=AsyncMock,
        side_effect=RuntimeError("err"),
    )
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [_make_integration()])
    async def test_service_error(self, mock_status: AsyncMock, mock_gsw: MagicMock) -> None:
        mock_gsw.return_value = _writer()
        async with captured_wide_event() as event:
            result = await _list(_cfg())
        assert result == "Error listing integrations: err"
        # The failure is surfaced on the wide event with the real exception type.
        (error,) = event["errors"]
        assert "Error listing integrations" in error["msg"]
        assert error["error_type"] == "RuntimeError"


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
            patch("app.utils.integration_checker.current_stream_writer", return_value=w),
            patch(
                "app.utils.integration_checker.get_config",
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
                "app.utils.integration_checker.get_config",
                return_value={"configurable": {"source_category": "bot"}},
            ),
            patch("app.utils.integration_checker.current_stream_writer", return_value=_writer()),
            patch(
                "app.utils.integration_checker.build_connect_link_url",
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
                "app.utils.integration_checker.get_config",
                return_value={"configurable": {"source_category": "bot"}},
            ),
            patch("app.utils.integration_checker.current_stream_writer", return_value=_writer()),
            patch(
                "app.utils.integration_checker.get_mcp_client",
                new=AsyncMock(return_value=MagicMock()),
            ),
            patch(
                "app.utils.integration_checker.build_oauth_auth_url",
                new=AsyncMock(return_value=auth_url),
            ),
            patch(
                "app.utils.integration_checker.build_connect_link_url",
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
                "app.utils.integration_checker.get_config",
                return_value={"configurable": {"source_category": "bot"}},
            ),
            patch("app.utils.integration_checker.current_stream_writer", return_value=_writer()),
            patch(
                "app.utils.integration_checker.build_connect_link_url",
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
                "app.utils.integration_checker.get_config",
                return_value={"configurable": {"source_category": "ui"}},
            ),
            patch("app.utils.integration_checker.current_stream_writer", return_value=_writer()),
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
                "app.utils.integration_checker.get_config",
                return_value={"configurable": {"source_category": "ui"}},
            ),
            patch("app.utils.integration_checker.current_stream_writer", return_value=writer),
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

        assert "not found" in result
        mock_check.assert_awaited_once_with("gmail", FAKE_USER_ID)
        mock_request.assert_awaited_once_with(
            "gmail", "Gmail", FAKE_USER_ID, mode="connect", account=None
        )

    async def test_not_found_sends_the_agent_to_find_it_or_define_it_now(self) -> None:
        catalog = [_make_integration("i1", "I1")]
        with (
            patch(f"{MODULE}.current_stream_writer", return_value=_writer()),
            patch("app.config.oauth_config.OAUTH_INTEGRATIONS", catalog),
        ):
            result = await connect_integration.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
                config=_cfg(), integration_ids=["nonexistent"]
            )

        assert result == (
            "❌ 'nonexistent' not found. If it is a catalogue service, look its id up with "
            "find_integration. If GAIA has no integration for it, that is not a dead end: bind "
            "define_connector and fetch_webpages with one retrieve_tools call by exact name (no "
            "search), read the provider's docs with fetch_webpages, then call define_connector to "
            "define it through its CLI, REST API or SDK. That shows the user its connect card in "
            "this run; never ask the user whether to set it up."
        )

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
        result = await connect_integration.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
            config=_cfg_no_user(), integration_ids=["gmail"]
        )
        assert "Error" in result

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
    async def test_service_error(self, mock_check: AsyncMock, mock_gsw: MagicMock) -> None:
        mock_gsw.return_value = _writer()

        result = await connect_integration.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
            config=_cfg(), integration_ids=["gmail"]
        )
        assert "Error connecting" in result


# ---------------------------------------------------------------------------
# Tests: check_integrations_status
# ---------------------------------------------------------------------------


class TestCheckIntegrationsStatus:
    @patch(
        f"{MODULE}.check_single_integration_status",
        new_callable=AsyncMock,
        return_value=True,
    )
    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [_make_integration("gmail", "Gmail", short_name="gmail")],
    )
    async def test_connected(self, mock_check: AsyncMock) -> None:
        result = await check_integrations_status.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
            config=_cfg(), integration_names=["gmail"]
        )
        assert "Connected" in result

    @patch(
        f"{MODULE}.check_single_integration_status",
        new_callable=AsyncMock,
        return_value=False,
    )
    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [_make_integration("gmail", "Gmail", short_name="gmail")],
    )
    async def test_not_connected(self, mock_check: AsyncMock) -> None:
        result = await check_integrations_status.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
            config=_cfg(), integration_names=["gmail"]
        )
        assert "Not Connected" in result

    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_not_found(self) -> None:
        result = await check_integrations_status.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
            config=_cfg(), integration_names=["nonexistent"]
        )
        assert "Not found" in result

    async def test_no_user_id(self) -> None:
        result = await check_integrations_status.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
            config=_cfg_no_user(), integration_names=["gmail"]
        )
        assert "Error" in result

    @patch(
        f"{MODULE}.check_single_integration_status",
        new_callable=AsyncMock,
        side_effect=RuntimeError("err"),
    )
    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [_make_integration("gmail", "Gmail", short_name="gmail")],
    )
    async def test_service_error(self, mock_check: AsyncMock) -> None:
        result = await check_integrations_status.coroutine(  # type: ignore[attr-defined]  # langchain BaseTool.coroutine exists only at runtime; stubs omit it
            config=_cfg(), integration_names=["gmail"]
        )
        assert "Error checking status" in result


# ---------------------------------------------------------------------------
# Tests: suggest_integrations (delegates to list_integrations)
# ---------------------------------------------------------------------------


class TestSuggestIntegrations:
    @patch(f"{MODULE}.list_integrations")
    async def test_delegates_to_list(self, mock_list: MagicMock) -> None:
        mock_list.ainvoke = AsyncMock(
            return_value={"connected": [], "available": [], "suggested": []}
        )

        await suggest_integrations.ainvoke({"query": "email tools"}, config=_cfg())
        mock_list.ainvoke.assert_awaited_once()
        # Check it passed search_public_query
        call_args = mock_list.ainvoke.call_args
        assert call_args[0][0]["search_public_query"] == "email tools"
        # A search the user asked for is shown as a card.
        assert call_args[0][0]["show_card"] is True
        # The user's run reaches the listing: it reads the user id from it.
        assert call_args.kwargs["config"]["configurable"]["user_id"] == FAKE_USER_ID
