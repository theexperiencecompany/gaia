"""Unit tests for the integration connect prompt (card + agent copy)."""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import pytest
from tests.integration_account_factories import make_integration_account, make_integration_record

from app.config.oauth_config import get_integration_by_id
from app.constants.connectors import CONNECTOR_CHAT_CONNECT_TASK
from app.constants.integrations import ACCOUNT_NEEDS_RECONNECT_HINT, ConnectMode, IntegrationStatus
from app.constants.waits import WaitCondition
from app.db.repositories.user_integrations import user_integration_repository
from app.helpers.mcp_helpers import get_mcp_oauth_redirect_uri
from app.models.mcp_config import MCPConfig
from app.schemas.vault import ConnectorKeyTarget, McpTokenTarget
from app.services.integrations.connect_copy import Ask, Renewal, ask_for
from app.services.integrations.connect_request import request_integration_connection
from app.services.integrations.integration_resolver import ResolvedIntegration
from app.services.integrations.standalone_auth import standalone_mcp_auth

# ---------------------------------------------------------------------------
# request_integration_connection
# ---------------------------------------------------------------------------

_FAKE_FRONTEND = "https://app.example.com"
_MAGIC_LINK = "https://app.example.com/connect/abc123"
_MCP_AUTH_URL = (
    "https://mcp.example.com/authorize?client_id=gaia&state=xyz"
    "&redirect_uri=https%3A%2F%2Fapi.example.com%2Fapi%2Fv1%2Fmcp%2Foauth%2Fcallback"
)


# The identity the status lookup is expected to be asked about.
_USER = "user1"
_INTEGRATION_ID = "gmail"


@contextmanager
def _mcp_oauth(build_url: AsyncMock) -> Iterator[MagicMock]:
    """Patch in a stand-in MCP client and the OAuth URL builder the checker calls with its token store."""
    client = MagicMock()
    with (
        patch(
            "app.services.integrations.standalone_auth.get_mcp_client",
            AsyncMock(return_value=client),
        ),
        patch("app.services.integrations.standalone_auth.build_oauth_auth_url", build_url),
    ):
        yield client


def _known_auth_url() -> AsyncMock:
    """Return an OAuth URL builder whose provider authorization URL is known to the test."""
    return AsyncMock(return_value=_MCP_AUTH_URL)


def _unavailable_auth_url() -> AsyncMock:
    """Return an OAuth URL builder whose discovery fails."""
    return AsyncMock(side_effect=RuntimeError("discovery failed"))


def _resolved_mcp(auth_type: str | None, integration_id: str = "posthog") -> ResolvedIntegration:
    """Return a resolvable custom MCP integration with the given auth type."""
    return ResolvedIntegration(
        integration_id=integration_id,
        name="Custom MCP",
        description="A custom MCP server",
        category="custom",
        managed_by="mcp",
        source="custom",
        requires_auth=True,
        auth_type=auth_type,
        mcp_config=MCPConfig(server_url="https://mcp.example.com/mcp", requires_auth=True),
        platform_integration=None,
        custom_doc=None,
    )


def _resolved_connector(integration_id: str) -> ResolvedIntegration:
    """Return the catalog connector as the resolver hands it back."""
    integration = get_integration_by_id(integration_id)
    assert integration is not None
    return ResolvedIntegration(
        integration_id=integration_id,
        name=integration.name,
        description=integration.description,
        category=integration.category,
        managed_by="connector",
        source="platform",
        requires_auth=True,
        auth_type=None,
        mcp_config=None,
        connector_config=integration.connector_config,
        platform_integration=integration,
        custom_doc=None,
    )


CHAT_RUN = {"conversation_id": "conv-1", "stream_id": "stream-1"}


SECRET_LINK = "https://gaia.example/s/code123"


@contextmanager
def _secret_links() -> Iterator[tuple[AsyncMock, AsyncMock]]:
    """Double the secret request a chat is sent a link to, yielding its open_request and the send."""
    with (
        patch(
            "app.services.vault.request_links.open_request", AsyncMock(return_value="request")
        ) as open_request,
        patch("app.services.vault.request_links.link_for", AsyncMock(return_value=SECRET_LINK)),
        patch("app.services.vault.request_links.tell_secret_link", AsyncMock()) as tell_link,
    ):
        yield open_request, tell_link


@contextmanager
def _bot_connector(integration_id: str) -> Iterator[tuple[AsyncMock, AsyncMock, AsyncMock]]:
    """Run a bot chat's ask for a catalog connector, yielding its sign-in enqueue, secret request and link send."""
    with (
        _graph_run("bot", run_ids=CHAT_RUN),
        patch(
            "app.services.integrations.connect_request.block_integration",
            AsyncMock(return_value=True),
        ),
        patch(
            "app.services.integrations.connect_request.is_integration_blocked",
            AsyncMock(return_value=False),
        ),
        patch("app.services.integrations.connect_request.wait_for_user", AsyncMock()),
        patch("app.services.integrations.connect_request._log_need", AsyncMock()),
        patch(
            "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
            AsyncMock(return_value=_resolved_connector(integration_id)),
        ),
        patch(
            "app.services.connectors.connect_offer.RedisPoolManager.get_pool",
            AsyncMock(return_value=ANY),
        ),
        patch("app.services.connectors.connect_offer.enqueue_worker_job", AsyncMock()) as enqueue,
        _secret_links() as (open_request, tell_link),
    ):
        yield enqueue, open_request, tell_link


@contextmanager
def _graph_run(
    category: str | None,
    connect_url: str | None = _MAGIC_LINK,
    *,
    expired: bool = False,
    execution_mode: str | None = None,
    frontend: str = _FAKE_FRONTEND,
    run_ids: Mapping[str, object] | None = None,
) -> Iterator[MagicMock]:
    """Run the prompt inside a graph run of category, yielding its stream writer.

    category=None simulates no runnable context; expired is the stored status
    distinguishing a dead grant from one never set up. The status stub checks
    its actual arguments so a wrong user/integration id fails loudly. run_ids
    are the run's own keys: its conversation, stream, step and thread.
    """

    async def _is_expired(user_id: str, integration_id: str) -> bool:
        return expired and (user_id, integration_id) == (_USER, _INTEGRATION_ID)

    writer = MagicMock()
    configurable: dict[str, object] = {"source_category": category}
    if execution_mode is not None:
        configurable["execution_mode"] = execution_mode
    configurable.update(run_ids or {})
    config_patch = (
        patch(
            "app.services.integrations.connect_request.get_config",
            side_effect=RuntimeError("no runnable context"),
        )
        if category is None
        else patch(
            "app.services.integrations.connect_request.get_config",
            return_value={"configurable": configurable},
        )
    )
    with (
        config_patch,
        patch(
            "app.services.integrations.connect_request.current_stream_writer", return_value=writer
        ),
        patch(
            "app.services.integrations.connect_copy.build_connect_link_url",
            AsyncMock(return_value=connect_url),
        ),
        _mcp_oauth(_known_auth_url()),
        patch("app.services.integrations.connect_request.settings") as mock_settings,
        patch.object(user_integration_repository, "is_expired", AsyncMock(side_effect=_is_expired)),
        patch.object(user_integration_repository, "get_for_user", AsyncMock(return_value=None)),
    ):
        mock_settings.FRONTEND_URL = frontend
        yield writer


class TestRequestIntegrationConnection:
    """The connect prompt is platform-aware: UI gets a card, non-UI embeds the connect URL inline."""

    async def test_ui_source_points_to_card_without_url(self) -> None:
        with _graph_run("ui"):
            msg = await request_integration_connection("gmail", "Gmail", "user1")
        assert "Gmail" in msg
        assert "card" in msg.lower()
        # The verb, not just the card: "connect" vs "reconnect" is the whole
        # distinction this copy exists to make.
        assert "connect button" in msg
        assert "reconnect button" not in msg
        assert "http" not in msg
        assert "/integrations" not in msg

    async def test_ui_source_emits_the_connect_card(self) -> None:
        """The UI copy promises a button was shown — so the card must be emitted."""
        with _graph_run("ui") as writer:
            await request_integration_connection("posthog", "PostHog", "user1")
        frames = [call.args[0] for call in writer.call_args_list]
        card = next(f for f in frames if "integration_connection_required" in f)
        assert card["integration_connection_required"]["integration_id"] == "posthog"
        assert "PostHog" in card["integration_connection_required"]["message"]

    @pytest.mark.parametrize("category", ["bot", "bg"])
    async def test_non_ui_prefers_login_free_connect_link(self, category: str) -> None:
        """A minted login-free link is used over the generic /integrations page, which requires GAIA login."""
        with _graph_run(category):
            msg = await request_integration_connection("gmail", "Gmail", "user1")
        assert _MAGIC_LINK in msg
        assert f"{_FAKE_FRONTEND}/integrations" not in msg

    @pytest.mark.parametrize("category", ["bot", "bg"])
    async def test_non_ui_falls_back_to_integrations_page(self, category: str) -> None:
        with _graph_run(category, connect_url=None):
            msg = await request_integration_connection("gmail", "Gmail", "user1")
        assert f"{_FAKE_FRONTEND}/integrations" in msg
        assert "connect Gmail there" in msg

    async def test_outside_runnable_context_defaults_to_url_and_skips_card(self) -> None:
        """No graph run means no stream to carry a card — the link must be inline."""
        with _graph_run(None) as writer:
            msg = await request_integration_connection("slack", "Slack", "user1")
        assert _MAGIC_LINK in msg
        assert writer.call_count == 0


class TestConnectAskIsRemembered:
    """The chat that shows the card is the one resumed when the user connects."""

    async def test_showing_the_card_keeps_the_chat_waiting_on_the_integration(self) -> None:
        with (
            _graph_run("ui", run_ids=CHAT_RUN),
            patch(
                "app.services.integrations.connect_request.block_integration",
                AsyncMock(return_value=True),
            ),
            patch(
                "app.services.integrations.connect_request.wait_for_user", AsyncMock()
            ) as remember,
        ):
            await request_integration_connection("gmail", "Gmail", _USER)

        remember.assert_awaited_once()
        run, user_id, condition, integration_id, name = remember.await_args.args
        assert (run.conversation_id, run.stream_id) == ("conv-1", "stream-1")
        assert (user_id, condition, integration_id, name) == (
            _USER,
            WaitCondition.INTEGRATION_CONNECTED,
            "gmail",
            "Gmail",
        )

    async def test_no_card_outside_a_run_means_no_chat_to_resume(self) -> None:
        with (
            _graph_run(None),
            patch(
                "app.services.integrations.connect_request.wait_for_user", AsyncMock()
            ) as remember,
        ):
            await request_integration_connection("gmail", "Gmail", _USER)

        remember.assert_not_awaited()


STEP = {"epoch": 2, "batch_start": 4, "cause_through": 5, "answers": ["u4"], "asked": True}


class TestTheNeedIsLoggedOnTheStepsConversation:
    """A first ask on a step run logs the need, so connecting continues the conversation."""

    async def test_a_first_ask_logs_the_need_with_its_step(self) -> None:
        with (
            _graph_run(
                "ui",
                run_ids={**CHAT_RUN, "conversation_step": STEP, "thread_id": "conv-1"},
            ),
            patch(
                "app.services.integrations.connect_request.block_integration",
                AsyncMock(return_value=True),
            ),
            patch("app.services.integrations.connect_request.wait_for_user", AsyncMock()),
            patch(
                "app.services.integrations.connect_request.record_integration_needed", AsyncMock()
            ) as logged,
        ):
            await request_integration_connection("gmail", "Gmail", _USER)

        logged.assert_awaited_once_with(STEP, "conv-1", _USER, "gmail", "Gmail")

    @pytest.mark.parametrize(
        ("run_ids", "first_ask"),
        [
            ({"thread_id": "conv-1"}, True),
            ({"conversation_step": STEP, "thread_id": ""}, True),
            ({"conversation_step": STEP}, True),
            ({"conversation_step": STEP, "thread_id": "conv-1"}, False),
        ],
        ids=["no-step", "empty-thread", "no-thread", "asked-before"],
    )
    async def test_nothing_is_logged_without_a_step_a_thread_or_a_first_ask(
        self, run_ids: Mapping[str, object], first_ask: bool
    ) -> None:
        with (
            _graph_run("ui", run_ids={**CHAT_RUN, **run_ids}),
            patch(
                "app.services.integrations.connect_request.block_integration",
                AsyncMock(return_value=first_ask),
            ),
            patch("app.services.integrations.connect_request.wait_for_user", AsyncMock()),
            patch(
                "app.services.integrations.connect_request.record_integration_needed", AsyncMock()
            ) as logged,
        ):
            await request_integration_connection("gmail", "Gmail", _USER)

        logged.assert_not_awaited()

    async def test_nothing_is_logged_outside_a_run(self) -> None:
        with (
            _graph_run(None),
            patch(
                "app.services.integrations.connect_request.record_integration_needed", AsyncMock()
            ) as logged,
        ):
            await request_integration_connection("gmail", "Gmail", _USER)

        logged.assert_not_awaited()


class TestExpiredConnectionPrompt:
    """The prompt reads the stored status itself to tell a dead grant from one never set up."""

    async def test_expired_copy_tells_the_agent_not_to_offer_a_first_time_connect(self) -> None:
        with _graph_run("ui", expired=True):
            expired = await request_integration_connection("gmail", "Gmail", "user1")
        with _graph_run("ui", expired=False):
            never = await request_integration_connection("gmail", "Gmail", "user1")

        assert "EXPIRED" in expired
        assert "sign in again" in expired
        assert "EXPIRED" not in never
        assert "sign in again" not in never

    async def test_expired_on_ui_says_reconnect_and_still_holds_the_url_back(self) -> None:
        with _graph_run("ui", expired=True):
            msg = await request_integration_connection("gmail", "Gmail", "user1")
        assert "reconnect button" in msg
        assert "http" not in msg

    async def test_expired_on_a_bot_without_a_link_says_reconnect_not_connect(self) -> None:
        with _graph_run("bot", connect_url=None, expired=True):
            msg = await request_integration_connection("gmail", "Gmail", "user1")
        assert "reconnect Gmail there" in msg

    @staticmethod
    def _card(writer: MagicMock) -> dict[str, object]:
        payload = writer.call_args.args[0]["integration_connection_required"]
        assert isinstance(payload, dict)
        return payload

    async def test_card_carries_the_expired_flag_both_ways(self) -> None:
        """The streamed payload's expired flag is what lets the card read as re-login vs first-time connect."""
        with _graph_run("ui", expired=True) as writer:
            await request_integration_connection("gmail", "Gmail", "user1")
        assert self._card(writer)["expired"] is True

        with _graph_run("ui", expired=False) as writer:
            await request_integration_connection("gmail", "Gmail", "user1")
        assert self._card(writer)["expired"] is False

    async def test_expired_card_copy_asks_the_user_to_sign_in_again(self) -> None:
        with _graph_run("ui", expired=True) as writer:
            await request_integration_connection("gmail", "Gmail", "user1")
        assert self._card(writer)["message"] == (
            "Your Gmail connection expired. Sign in again to keep using it."
        )

        with _graph_run("ui", expired=False) as writer:
            await request_integration_connection("gmail", "Gmail", "user1")
        assert self._card(writer)["message"] == (
            "To use Gmail features, please connect your account first."
        )

    @pytest.mark.parametrize(
        ("connector_id", "name", "card"),
        [
            (
                "resend",
                "Resend",
                "Your Resend key stopped working. Paste a new key to keep using it.",
            ),
            (
                "flyctl",
                "Fly.io CLI",
                "Your Fly.io CLI connection expired. Sign in again or paste a new key to keep "
                "using it.",
            ),
        ],
    )
    async def test_an_expired_connector_is_renewed_the_way_it_connects(
        self, connector_id: str, name: str, card: str
    ) -> None:
        with (
            _graph_run("ui") as writer,
            patch.object(user_integration_repository, "is_expired", AsyncMock(return_value=True)),
            patch(
                "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
                AsyncMock(return_value=_resolved_connector(connector_id)),
            ),
        ):
            msg = await request_integration_connection(
                connector_id, name, "user1", mode=ConnectMode.RECONNECT
            )
        assert self._card(writer)["message"] == card
        assert ("must sign in" in msg) is (connector_id == "flyctl"), msg

    @pytest.mark.parametrize(
        ("renewal", "ask"),
        [
            (
                Renewal.KEY,
                Ask(
                    card="Your Resend key stopped working. Paste a new key to keep using it.",
                    lead="The user's Resend key stopped working: the provider refuses it, so "
                    "they must paste a new key. Do NOT tell them to sign in, or to connect Resend "
                    "for the first time.",
                    verb="paste a new key for",
                    gap="the Resend key stopped working",
                    button="card to paste a new key",
                ),
            ),
            (
                Renewal.SIGN_IN,
                Ask(
                    card="Your Resend connection expired. Sign in again to keep using it.",
                    lead="The user's Resend connection EXPIRED. They had it connected and the "
                    "access has since died, so they must sign in again. Do NOT tell them to "
                    "connect Resend for the first time.",
                    verb="reconnect",
                    gap="the Resend connection expired",
                    button="reconnect button",
                ),
            ),
            (
                Renewal.SIGN_IN_OR_KEY,
                Ask(
                    card="Your Resend connection expired. Sign in again or paste a new key to "
                    "keep using it.",
                    lead="The user's Resend connection EXPIRED. They had it connected and the "
                    "access has since died, so they must sign in again or paste a new key. Do "
                    "NOT tell them to connect Resend for the first time.",
                    verb="reconnect",
                    gap="the Resend connection expired",
                    button="reconnect button",
                ),
            ),
        ],
    )
    def test_an_expiry_is_worded_for_how_the_connection_renews(
        self, renewal: Renewal, ask: Ask
    ) -> None:
        assert ask_for(ConnectMode.RECONNECT, True, "Resend", None, renewal) == ask

    @pytest.mark.regression
    async def test_forced_reauthorization_is_presented_as_reconnect_and_mints_a_fresh_link(
        self,
    ) -> None:
        with _graph_run("ui") as writer:
            ui_message = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )

        assert "reconnect button" in ui_message
        assert _MCP_AUTH_URL in ui_message
        card = self._card(writer)
        assert card["expired"] is True
        assert "reauthorize" in str(card["message"]).lower()

        with _graph_run("bot"):
            bot_message = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )

        assert _MAGIC_LINK in bot_message
        assert _MCP_AUTH_URL not in bot_message
        assert "reconnect" in bot_message.lower()

    @pytest.mark.regression
    async def test_forced_reauthorization_copy_is_exact(self) -> None:
        """The reconnect wording is user-facing copy; pin it verbatim."""
        with _graph_run("ui") as writer:
            ui_message = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )
        card = self._card(writer)
        assert card["message"] == (
            "Your PostHog connection needs fresh authorization. Reauthorize to keep using it."
        )
        assert (
            "The user's PostHog connection needs fresh authorization; "
            "they need to reconnect to refresh access. A reconnect button has been shown"
        ) in ui_message
        assert _MCP_AUTH_URL in ui_message

        with _graph_run("bg", execution_mode="background"):
            bg_message = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )
        assert "the PostHog connection needs a refresh" in bg_message


class TestStandaloneMcpAuthorization:
    """OAuth MCP servers give bots the connect link; token-only servers say there is no URL."""

    async def test_oauth_mcp_url_is_relayed_on_ui_and_bots_get_the_connect_link(self) -> None:
        build_url = _known_auth_url()
        with _graph_run("ui"), _mcp_oauth(build_url) as client:
            with patch(
                "app.services.integrations.standalone_auth.get_mcp_client",
                AsyncMock(return_value=client),
            ) as get_client:
                ui_message = await request_integration_connection(
                    "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
                )

        # the OAuth state is minted in the requesting user's own token store
        get_client.assert_awaited_once_with(user_id="user1")
        build_url.assert_awaited_once_with(
            client.token_store,
            integration_id="posthog",
            redirect_uri=get_mcp_oauth_redirect_uri(),
            redirect_path="/integrations",
        )
        assert _MCP_AUTH_URL in ui_message
        assert "clickable link" in ui_message

        with _graph_run("bot"):
            bot_message = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )

        assert _MAGIC_LINK in bot_message
        assert "valid for 1 hour" in bot_message
        assert _MCP_AUTH_URL not in bot_message

    async def test_token_only_mcp_says_so_and_never_mints_a_connect_link(self) -> None:
        with (
            _graph_run("bot"),
            patch(
                "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
                AsyncMock(return_value=_resolved_mcp("bearer")),
            ),
        ):
            message = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )

        assert "API key" in message
        assert "no standalone authorization URL exists" in message
        assert _MAGIC_LINK not in message
        assert f"{_FAKE_FRONTEND}/integrations" in message

    async def test_token_only_mcp_still_shows_the_ui_card(self) -> None:
        with (
            _graph_run("ui") as writer,
            patch(
                "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
                AsyncMock(return_value=_resolved_mcp("bearer")),
            ),
        ):
            message = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )

        card = writer.call_args.args[0]["integration_connection_required"]
        assert card["expired"] is True
        assert "API key" in message
        assert "no standalone authorization URL exists" in message

    async def test_a_chat_app_never_mints_a_provider_url_it_will_not_send(self) -> None:
        """The connect link starts its own OAuth flow, so building one here only parks a dead state."""
        build_url = _unavailable_auth_url()
        with _graph_run("bot"), _mcp_oauth(build_url):
            message = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )

        build_url.assert_not_awaited()
        assert _MAGIC_LINK in message


class TestExactCopyPerBranch:
    """Pin the whole instruction per channel and auth kind, not just a substring.

    The agent acts on these sentences, so a mutation that swaps one clause for a
    similar one must fail here rather than reach a user.
    """

    async def test_background_token_only(self) -> None:
        with (
            _graph_run("bg", execution_mode="background"),
            patch(
                "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
                AsyncMock(return_value=_resolved_mcp("bearer")),
            ),
        ):
            msg = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )
        assert msg == (
            "The user's PostHog connection needs fresh authorization; they need to reconnect "
            "to refresh access. This integration authenticates with an API key, so no "
            "standalone authorization URL exists. This is a background run and no user is "
            "present to enter it, so retrying PostHog this run cannot succeed. Record in your "
            "result that the PostHog connection needs a refresh and that the user must enter "
            f"the API key at {_FAKE_FRONTEND}/integrations, then carry on with the rest of the "
            "task."
        )

    async def test_background_classification_failure(self) -> None:
        with (
            _graph_run("bg", execution_mode="background"),
            patch(
                "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
                AsyncMock(side_effect=RuntimeError("discovery failed")),
            ),
        ):
            msg = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )
        assert msg == (
            "The user's PostHog connection needs fresh authorization; they need to reconnect "
            "to refresh access. No standalone authorization URL is available for this "
            "integration. This is a background run and no user is present, so retrying PostHog "
            "this run cannot succeed. Record in your result that the PostHog connection needs "
            f"a refresh (the user can reconnect it at {_FAKE_FRONTEND}/integrations), then "
            "carry on with the rest of the task."
        )

    async def test_ui_oauth(self) -> None:
        with _graph_run("ui"):
            msg = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )
        assert msg == (
            "The user's PostHog connection needs fresh authorization; they need to reconnect "
            "to refresh access. A reconnect button has been shown to the user, and a "
            f"standalone authorization URL is available: {_MCP_AUTH_URL}. Relay that URL "
            "verbatim as a clickable link so the user can reconnect even if the card is not "
            "visible. "
            "Nothing more can be done with PostHog until they do, so do not call any PostHog tool again "
            "this run. The work picks up by itself once they do, so finish the rest of the task "
            "and say in a few words what will happen then."
        )

    async def test_ui_token_only(self) -> None:
        with (
            _graph_run("ui"),
            patch(
                "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
                AsyncMock(return_value=_resolved_mcp("bearer")),
            ),
        ):
            msg = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )
        assert msg == (
            "The user's PostHog connection needs fresh authorization; they need to reconnect "
            "to refresh access. This integration authenticates with an API key, so no "
            "standalone authorization URL exists. A reconnect button has been shown to the "
            "user, and the card asks for the key itself, so never ask them to connect, paste or click "
            "anything, and never mention the card. "
            "Nothing more can be done with PostHog until they do, so do not call any PostHog tool again "
            "this run. The work picks up by itself once they do, so finish the rest of the task "
            "and say in a few words what will happen then."
        )

    async def test_ui_connector_with_a_key_only_names_the_key_the_card_asks_for(self) -> None:
        with (
            _graph_run("ui"),
            patch(
                "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
                AsyncMock(return_value=_resolved_connector("resend")),
            ),
        ):
            msg = await request_integration_connection("resend", "Resend", "user1")
        assert msg == (
            "Resend needs to be connected. A connect button has been shown to the user. "
            "The card asks them for the Resend API key, so never ask them to connect, "
            "paste or click anything, and never mention the card. "
            "Nothing more can be done with Resend until they do, so do not call any Resend "
            "tool again this run. The work picks up by itself once they do, so finish the rest "
            "of the task and say in a few words what will happen then."
        )

    async def test_ui_connector_that_signs_in_says_so_before_the_key(self) -> None:
        with (
            _graph_run("ui"),
            patch(
                "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
                AsyncMock(return_value=_resolved_connector("flyctl")),
            ),
        ):
            msg = await request_integration_connection("flyctl", "Fly.io CLI", "user1")
        assert msg == (
            "Fly.io CLI needs to be connected. A connect button has been shown to the user. "
            "The card lets them sign in through the CLI's own login (the default) or enter "
            "the personal access token instead, so never ask them to connect, "
            "paste or click anything, and never mention the card. "
            "Nothing more can be done with Fly.io CLI until they do, so do not call any Fly.io CLI "
            "tool again this run. The work picks up by itself once they do, so finish the rest "
            "of the task and say in a few words what will happen then."
        )

    async def test_bot_key_connector_has_its_link_sent_in_the_chat_not_an_ask_to_paste_the_key(
        self,
    ) -> None:
        with _bot_connector("resend") as (enqueue, open_request, tell_link):
            msg = await request_integration_connection("resend", "Resend", "user1")
        open_request.assert_awaited_once_with(
            "user1",
            ConnectorKeyTarget(integration_id="resend"),
            "to connect Resend to GAIA",
            "conv-1",
            by_link=True,
        )
        tell_link.assert_awaited_once_with(
            "conv-1", "user1", "Connect Resend", "stream-1:resend", SECRET_LINK
        )
        enqueue.assert_not_awaited()
        assert msg == (
            "Resend needs to be connected. The link where they add their key is being sent to "
            "the user in this chat, so never ask them to connect, paste or click anything, and "
            "never mention the card. Do not repeat the link. "
            "Nothing more can be done with Resend until they do, so do not call any Resend "
            "tool again this run. The work picks up by itself once they do, so finish the rest "
            "of the task and say in a few words what will happen then."
        )

    async def test_bot_signing_in_connector_has_its_sign_in_link_sent_in_the_chat(self) -> None:
        with _bot_connector("flyctl") as (enqueue, open_request, tell_link):
            msg = await request_integration_connection("flyctl", "Fly.io CLI", "user1")
        enqueue.assert_awaited_once_with(
            ANY, CONNECTOR_CHAT_CONNECT_TASK, "user1", "conv-1", "flyctl"
        )
        open_request.assert_not_awaited()
        tell_link.assert_not_awaited()
        assert msg.startswith("Fly.io CLI needs to be connected. The sign-in link is being sent")

    async def test_connector_asked_for_with_no_conversation_to_tell_points_at_the_integrations_page(
        self,
    ) -> None:
        with (
            _graph_run("bot"),
            patch(
                "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
                AsyncMock(return_value=_resolved_connector("resend")),
            ),
        ):
            msg = await request_integration_connection("resend", "Resend", "user1")
        assert f"{_FAKE_FRONTEND}/integrations" in msg

    async def test_a_preferred_surface_is_connected_for_the_same_user_in_the_same_mode(
        self,
    ) -> None:
        surface = SimpleNamespace(id="gmail", name="Gmail")
        with (
            _graph_run("ui", expired=True),
            patch(
                "app.services.integrations.connect_request.preferred_surface",
                side_effect=[surface, None],
            ) as pick,
        ):
            msg = await request_integration_connection("github", "GitHub", "user1")

        assert pick.call_count == 2
        assert msg.startswith("The user's Gmail connection EXPIRED")

    async def test_a_preferred_surface_keeps_the_account_being_reconnected(self) -> None:
        surface = SimpleNamespace(id="gmail", name="Gmail")
        with (
            _graph_run("ui"),
            patch(
                "app.services.integrations.connect_request.preferred_surface",
                side_effect=[surface, None],
            ),
        ):
            msg = await request_integration_connection(
                "github",
                "GitHub",
                "user1",
                account=make_integration_account(
                    "ca_work", IntegrationStatus.EXPIRED, label="work@acme.com"
                ),
            )

        assert "work@acme.com" in msg

    async def test_background_connector_is_recorded_as_not_connected(self) -> None:
        with (
            _graph_run("bg", execution_mode="background"),
            patch(
                "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
                AsyncMock(return_value=_resolved_connector("resend")),
            ),
        ):
            msg = await request_integration_connection("resend", "Resend", "user1")
        assert msg == (
            "Resend needs to be connected. No standalone authorization URL is available for "
            "this integration. This is a background run and no user is present, so retrying "
            "Resend this run cannot succeed. Record in your result that Resend is not connected "
            f"(the user can connect it at {_FAKE_FRONTEND}/integrations), then carry on with "
            "the rest of the task."
        )

    async def test_ui_unavailable(self) -> None:
        with (
            _graph_run("ui"),
            _mcp_oauth(_unavailable_auth_url()),
        ):
            msg = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )
        assert msg == (
            "The user's PostHog connection needs fresh authorization; they need to reconnect "
            "to refresh access. A reconnect button has been shown to the user, but no "
            "standalone authorization URL is available right now. The card asks them itself, so "
            "never ask them to connect, paste or click anything, and never mention the card. "
            "Nothing more can be done with PostHog until they do, so do not call any PostHog tool again "
            "this run. The work picks up by itself once they do, so finish the rest of the task "
            "and say in a few words what will happen then."
        )

    async def test_bot_oauth(self) -> None:
        with _graph_run("bot"):
            msg = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )
        assert msg == (
            "The user's PostHog connection needs fresh authorization; they need to reconnect "
            "to refresh access. The user is on a text-only platform (no UI). Include this URL "
            "verbatim in your result so the comms agent can relay it to the user, and tell "
            f"them it is valid for 1 hour: {_MAGIC_LINK}"
        )

    async def test_bot_token_only(self) -> None:
        with (
            _graph_run("bot"),
            patch(
                "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
                AsyncMock(return_value=_resolved_mcp("bearer")),
            ),
        ):
            msg = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )
        assert msg == (
            "The user's PostHog connection needs fresh authorization; they need to reconnect "
            "to refresh access. This integration authenticates with an API key, so no "
            "standalone authorization URL exists. The user is on a text-only platform (no UI); "
            f"ask them to open {_FAKE_FRONTEND}/integrations and enter the API key to connect "
            "PostHog there."
        )

    async def test_bot_token_only_in_a_chat_is_sent_a_link_to_enter_the_token(self) -> None:
        with (
            _graph_run("bot", run_ids=CHAT_RUN),
            patch(
                "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
                AsyncMock(return_value=_resolved_mcp("bearer")),
            ),
            _secret_links() as (open_request, tell_link),
        ):
            msg = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )

        open_request.assert_awaited_once_with(
            "user1",
            McpTokenTarget(integration_id="posthog"),
            "to connect PostHog to GAIA",
            "conv-1",
            by_link=True,
        )
        tell_link.assert_awaited_once_with(
            "conv-1", "user1", "Connect PostHog", "stream-1:posthog", SECRET_LINK
        )
        assert "The link where they add the API token is being sent to the user" in msg
        assert "do not call any PostHog tool again this run" in msg
        assert SECRET_LINK not in msg

    async def test_bot_gets_the_connect_link_for_an_oauth_integration(self) -> None:
        with _graph_run("bot"), _mcp_oauth(AsyncMock(return_value=None)):
            msg = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )
        assert msg == (
            "The user's PostHog connection needs fresh authorization; they need to reconnect "
            "to refresh access. The user is on a text-only platform (no UI). Include this URL "
            "verbatim in your result so the comms agent can relay it to the user, and tell "
            f"them it is valid for 1 hour: {_MAGIC_LINK}"
        )

    async def test_ui_treats_a_missing_oauth_url_as_no_url(self) -> None:
        with _graph_run("ui"), _mcp_oauth(AsyncMock(return_value=None)):
            msg = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )
        assert msg == (
            "The user's PostHog connection needs fresh authorization; they need to reconnect "
            "to refresh access. A reconnect button has been shown to the user, so do NOT "
            "include any URL in your reply, the UI card handles it. The card asks them itself, so "
            "never ask them to connect, paste or click anything, and never mention the card. "
            "Nothing more can be done with PostHog until they do, so do not call any PostHog tool again "
            "this run. The work picks up by itself once they do, so finish the rest of the task "
            "and say in a few words what will happen then."
        )


class TestStandaloneMcpAuthClassification:
    """standalone_mcp_auth decides the auth kind without touching the network when it can."""

    async def test_a_composio_integration_is_not_mcp_even_with_a_config(self) -> None:
        resolved = _resolved_mcp("oauth")
        resolved.managed_by = "composio"
        with patch(
            "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
            AsyncMock(return_value=resolved),
        ):
            auth = await standalone_mcp_auth("user1", "posthog", build_url=True)
        assert auth.kind == "not_mcp"
        assert auth.url is None

    async def test_unknown_integration_is_not_mcp(self) -> None:
        with patch(
            "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
            AsyncMock(return_value=None),
        ):
            auth = await standalone_mcp_auth("user1", "posthog", build_url=True)
        assert auth.kind == "not_mcp"

    async def test_mcp_without_a_config_is_not_mcp(self) -> None:
        resolved = _resolved_mcp("oauth")
        resolved.mcp_config = None
        with patch(
            "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
            AsyncMock(return_value=resolved),
        ):
            auth = await standalone_mcp_auth("user1", "posthog", build_url=True)
        assert auth.kind == "not_mcp"

    async def test_mcp_that_needs_no_auth_is_not_mcp(self) -> None:
        resolved = _resolved_mcp("oauth")
        resolved.requires_auth = False
        with patch(
            "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
            AsyncMock(return_value=resolved),
        ):
            auth = await standalone_mcp_auth("user1", "posthog", build_url=True)
        assert auth.kind == "not_mcp"

    async def test_bearer_server_is_token_only(self) -> None:
        with (
            patch(
                "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
                AsyncMock(return_value=_resolved_mcp("bearer")),
            ),
            patch("app.services.integrations.standalone_auth.get_mcp_client") as get_client,
        ):
            auth = await standalone_mcp_auth("user1", "posthog", build_url=True)
        assert auth.kind == "token_only"
        get_client.assert_not_awaited()

    async def test_oauth_without_building_the_url_stays_oauth(self) -> None:
        with (
            patch(
                "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
                AsyncMock(return_value=_resolved_mcp("oauth")),
            ),
            patch("app.services.integrations.standalone_auth.get_mcp_client") as get_client,
        ):
            auth = await standalone_mcp_auth("user1", "posthog", build_url=False)
        assert auth.kind == "oauth"
        assert auth.url is None
        get_client.assert_not_awaited()

    async def test_discovery_failure_is_unavailable_and_logged(self) -> None:
        with (
            patch(
                "app.services.integrations.standalone_auth.IntegrationResolver.resolve",
                AsyncMock(side_effect=RuntimeError("boom")),
            ),
            patch("app.services.integrations.standalone_auth.log.warning") as warning,
        ):
            auth = await standalone_mcp_auth("user1", "posthog", build_url=True)
        assert auth.kind == "unavailable"
        warning.assert_called_once_with(
            "MCP standalone authorization URL unavailable",
            integration_id="posthog",
            error_type="RuntimeError",
            error="boom",
        )


class TestAddAccountPrompt:
    """Adding an account asks for another sign-in while the current accounts stay connected."""

    @staticmethod
    def _card(writer: MagicMock) -> dict[str, object]:
        payload = writer.call_args.args[0]["integration_connection_required"]
        assert isinstance(payload, dict)
        return payload

    @pytest.mark.parametrize("expired", [False, True], ids=["live", "all_expired"])
    async def test_the_card_asks_to_add_an_account_and_is_never_a_reconnect(
        self, expired: bool
    ) -> None:
        record = make_integration_record(
            make_integration_account("ca_1", label="me@gmail.com"),
            make_integration_account("ca_2", label="work@acme.com", nickname="Work"),
            user_id=_USER,
            primary="ca_2",
        )
        with (
            _graph_run("ui", expired=expired) as writer,
            patch.object(
                user_integration_repository, "get_for_user", AsyncMock(return_value=record)
            ) as lookup,
        ):
            msg = await request_integration_connection(
                "gmail", "Gmail", "user1", mode=ConnectMode.ADD_ACCOUNT
            )

        assert self._card(writer) == {
            "integration_id": "gmail",
            "integration_name": "Gmail",
            "expired": False,
            "add_account": True,
            "message": "Add another Gmail account. Sign in with the account you want to add.",
            # The primary first, so the card reads the way the user thinks of them.
            "connected_accounts": ["Work", "me@gmail.com"],
            "reconnect_account": None,
        }
        lookup.assert_awaited_once_with(_USER, _INTEGRATION_ID)
        assert msg == (
            "The user wants to add another Gmail account; their current accounts stay "
            "connected. A button to add the account has been shown to the user, so do NOT "
            "include any URL in your reply, the UI card handles it. The card asks them itself, so "
            "never ask them to connect, paste or click anything, and never mention the card. "
            "Nothing more can be done with Gmail until they do, so do not call any Gmail tool again "
            "this run. The work picks up by itself once they do, so finish the rest of the task "
            "and say in a few words what will happen then."
        )

    async def test_a_bot_gets_the_single_use_link(self) -> None:
        with _graph_run("bot"):
            msg = await request_integration_connection(
                "gmail", "Gmail", "user1", mode=ConnectMode.ADD_ACCOUNT
            )

        assert msg.startswith("The user wants to add another Gmail account;")
        assert msg.endswith(f"valid for 1 hour: {_MAGIC_LINK}")

    async def test_a_bot_without_a_link_is_sent_to_the_integrations_page(self) -> None:
        with _graph_run("bot", connect_url=None):
            msg = await request_integration_connection(
                "gmail", "Gmail", "user1", mode=ConnectMode.ADD_ACCOUNT
            )

        assert msg.endswith(
            f"Ask them to open {_FAKE_FRONTEND}/integrations and add another account to Gmail there."
        )

    async def test_other_modes_stream_no_add_account_flag(self) -> None:
        with _graph_run("ui") as writer:
            await request_integration_connection("gmail", "Gmail", "user1")
        assert self._card(writer)["add_account"] is False
        assert self._card(writer)["connected_accounts"] == []

        with _graph_run("ui") as writer:
            await request_integration_connection(
                "gmail", "Gmail", "user1", mode=ConnectMode.RECONNECT
            )
        assert self._card(writer)["add_account"] is False


class TestAccountReconnectPrompt:
    """One expired account is signed back in place, named on the card and in the link."""

    _DEAD = make_integration_account("ca_work", IntegrationStatus.EXPIRED, label="work@acme.com")

    async def test_the_card_names_the_account_and_carries_its_id(self) -> None:
        # The integration itself stays connected while another account works.
        with _graph_run("ui", expired=False) as writer:
            msg = await request_integration_connection(
                "gmail", "Gmail", "user1", mode=ConnectMode.RECONNECT, account=self._DEAD
            )

        assert writer.call_args.args[0]["integration_connection_required"] == {
            "integration_id": "gmail",
            "integration_name": "Gmail",
            "expired": True,
            "add_account": False,
            "message": "Your Gmail account work@acme.com lost its connection. Sign in as "
            "work@acme.com again to keep using it.",
            "connected_accounts": [],
            "reconnect_account": {"id": "ca_work", "name": "work@acme.com"},
        }
        assert msg == (
            "The user's Gmail account work@acme.com lost its connection and must be signed in "
            f"again. {ACCOUNT_NEEDS_RECONNECT_HINT} A reconnect button has been shown to the "
            "user, so do NOT include any URL in your reply, the UI card handles it. The card asks "
            "them itself, so never ask them to connect, paste or click anything, and never "
            "mention the card. "
            "Nothing more can be done with Gmail until they do, so do not call any Gmail tool again "
            "this run. The work picks up by itself once they do, so finish the rest of the task "
            "and say in a few words what will happen then."
        )

    async def test_a_background_run_records_which_account_lost_its_connection(self) -> None:
        with _graph_run("bg", execution_mode="background"):
            msg = await request_integration_connection(
                "gmail", "Gmail", "user1", mode=ConnectMode.RECONNECT, account=self._DEAD
            )

        assert msg == (
            "The user's Gmail account work@acme.com lost its connection and must be signed in "
            f"again. {ACCOUNT_NEEDS_RECONNECT_HINT} This is a background run and no user is "
            "present to reconnect it, so retrying Gmail this run cannot succeed. Record in your "
            "result that the Gmail account work@acme.com lost its connection (the user can "
            f"reconnect it at {_FAKE_FRONTEND}/integrations), then carry on with the rest of "
            "the task."
        )

    async def test_a_bot_link_signs_that_account_back_in(self) -> None:
        mint = AsyncMock(return_value=_MAGIC_LINK)
        with (
            _graph_run("bot"),
            patch("app.services.integrations.connect_copy.build_connect_link_url", mint),
        ):
            msg = await request_integration_connection(
                "gmail", "Gmail", "user1", mode=ConnectMode.RECONNECT, account=self._DEAD
            )

        mint.assert_awaited_once_with("user1", "gmail", "ca_work")
        assert msg.endswith(f"valid for 1 hour: {_MAGIC_LINK}")


class TestExactCopyPerMode:
    """The agent acts on these sentences, so each mode's wording is pinned whole."""

    async def test_a_first_connect_on_ui(self) -> None:
        with _graph_run("ui"):
            msg = await request_integration_connection("gmail", "Gmail", "user1")
        assert msg == (
            "Gmail needs to be connected. A connect button has been shown to the user, so do "
            "NOT include any URL in your reply, the UI card handles it. The card asks "
            "them itself, so never ask them to connect, paste or click anything, and never "
            "mention the card. "
            "Nothing more can be done with Gmail until they do, so do not call any Gmail tool again "
            "this run. The work picks up by itself once they do, so finish the rest of the task "
            "and say in a few words what will happen then."
        )

    async def test_an_expired_connection_on_ui(self) -> None:
        with _graph_run("ui", expired=True):
            msg = await request_integration_connection("gmail", "Gmail", "user1")
        assert msg.endswith(
            "Do NOT tell them to connect Gmail for the first time. A reconnect button has been "
            "shown to the user, so do NOT include any URL in your reply, the UI card handles "
            "it. The card asks them itself, so never ask them to connect, paste or click "
            "anything, and never mention the card. "
            "Nothing more can be done with Gmail until they do, so do not call any Gmail tool again "
            "this run. The work picks up by itself once they do, so finish the rest of the task "
            "and say in a few words what will happen then."
        )

    async def test_a_requested_reconnect_in_the_background(self) -> None:
        with _graph_run("bg", execution_mode="background"):
            msg = await request_integration_connection(
                "posthog", "PostHog", "user1", mode=ConnectMode.RECONNECT
            )
        assert msg == (
            "The user's PostHog connection needs fresh authorization; they need to reconnect "
            "to refresh access. This is a background run and no user is present to reconnect "
            "it, so retrying PostHog this run cannot succeed. Record in your result that the "
            "PostHog connection needs a refresh (the user can reconnect it at "
            f"{_FAKE_FRONTEND}/integrations), then carry on with the rest of the task."
        )

    async def test_adding_an_account_in_the_background(self) -> None:
        with _graph_run("bg", execution_mode="background"):
            msg = await request_integration_connection(
                "gmail", "Gmail", "user1", mode=ConnectMode.ADD_ACCOUNT
            )
        assert msg == (
            "The user wants to add another Gmail account; their current accounts stay "
            "connected. This is a background run and no user is present to add another "
            "account to it, so retrying Gmail this run cannot succeed. Record in your result "
            "that another Gmail account was not added (the user can add another account to it "
            f"at {_FAKE_FRONTEND}/integrations), then carry on with the rest of the task."
        )


class TestBackgroundRunPrompt:
    """A background run has nobody to click a card or a link, so it must not wait to retry."""

    @pytest.mark.regression
    async def test_background_copy_says_carry_on_and_never_asks_to_retry(self) -> None:
        with _graph_run("bg", execution_mode="background"):
            msg = await request_integration_connection("gmail", "Gmail", "user1")

        assert "Gmail needs to be connected" in msg
        assert "no user is present" in msg
        assert "carry on with the rest of the task" in msg
        assert "try again" not in msg
        # The single-use link dies within the hour; the result is read later.
        assert _MAGIC_LINK not in msg
        assert f"{_FAKE_FRONTEND}/integrations" in msg

    @pytest.mark.regression
    async def test_background_copy_for_an_expired_grant_says_sign_in_again(self) -> None:
        with _graph_run("bg", execution_mode="background", expired=True):
            msg = await request_integration_connection("gmail", "Gmail", "user1")

        assert "EXPIRED" in msg
        assert "carry on with the rest of the task" in msg

    async def test_background_copy_names_the_gap_and_where_to_connect(self) -> None:
        # A host ending in X shows only the trailing slash is stripped.
        with _graph_run("bg", execution_mode="background", frontend="https://GAIA.BOX/"):
            msg = await request_integration_connection("gmail", "Gmail", "user1")

        assert msg == (
            "Gmail needs to be connected. This is a background run and no user is present to "
            "connect it, so retrying Gmail this run cannot succeed. Record in your result that "
            "Gmail is not connected (the user can connect it at "
            "https://GAIA.BOX/integrations), then carry on with the rest of the task."
        )

    async def test_background_copy_for_an_expired_grant_names_the_expired_connection(
        self,
    ) -> None:
        with _graph_run("bg", execution_mode="background", expired=True):
            msg = await request_integration_connection("gmail", "Gmail", "user1")

        assert msg.endswith(
            "This is a background run and no user is present to reconnect it, so retrying "
            "Gmail this run cannot succeed. Record in your result that the Gmail connection "
            "expired (the user can reconnect it at https://app.example.com/integrations), then "
            "carry on with the rest of the task."
        )


class TestOneCardPerProvider:
    """Two integrations that reach one provider show one connect card per run."""

    @staticmethod
    @contextmanager
    def _run_blocks() -> Iterator[set[tuple[str, str]]]:
        shown: set[tuple[str, str]] = set()

        async def _block(stream_id: str, integration_id: str) -> bool:
            first = (stream_id, integration_id) not in shown
            shown.add((stream_id, integration_id))
            return first

        async def _blocked(stream_id: str, integration_id: str) -> bool:
            return (stream_id, integration_id) in shown

        with (
            patch(
                "app.services.integrations.connect_request.block_integration", side_effect=_block
            ),
            patch(
                "app.services.integrations.connect_request.is_integration_blocked",
                side_effect=_blocked,
            ),
            patch("app.services.integrations.connect_request.wait_for_user", AsyncMock()),
            patch("app.services.integrations.connect_request._log_need", AsyncMock()),
        ):
            yield shown

    @pytest.mark.parametrize(
        ("first", "second"),
        [("github", "github-cli"), ("github-cli", "github"), ("resend", "resend-sdk")],
    )
    async def test_a_second_integration_for_the_same_provider_shows_no_second_card(
        self, first: str, second: str
    ) -> None:
        with self._run_blocks(), _graph_run("ui", run_ids=CHAT_RUN) as writer:
            await request_integration_connection(first, first, _USER)
            message = await request_integration_connection(second, second, _USER)

        cards = [
            frame["integration_connection_required"]["integration_id"]
            for frame in (c.args[0] for c in writer.call_args_list)
            if "integration_connection_required" in frame
        ]
        assert cards == [first]
        assert f"'{first}'" in message

    async def test_the_second_integration_is_told_to_wait_for_the_first(self) -> None:
        with self._run_blocks(), _graph_run("ui", run_ids=CHAT_RUN):
            await request_integration_connection("github", "GitHub", _USER)
            message = await request_integration_connection("github-cli", "GitHub CLI", _USER)

        assert message == (
            "This run already asked the user to connect GitHub ('github'), which reaches the "
            "same provider as GitHub CLI, so no second card was shown. Use 'github' once it is "
            "connected; offer GitHub CLI only if the user asks for it by name."
        )

    async def test_integrations_for_different_providers_each_show_their_card(self) -> None:
        with self._run_blocks(), _graph_run("ui", run_ids=CHAT_RUN) as writer:
            await request_integration_connection("github-cli", "GitHub CLI", _USER)
            await request_integration_connection("resend", "Resend", _USER)

        assert len(writer.call_args_list) == 2

    @pytest.mark.parametrize(
        ("asked_for", "request_text", "shown"),
        [
            ("github", "Connect the GitHub CLI and list my repos", "github-cli"),
            ("stripe-sdk", "Connect Stripe and show my balance", "stripe-cli"),
            ("github", "Connect GitHub and list my repos", "github"),
            ("stripe-cli", "Connect Stripe and show my balance", "stripe-cli"),
            ("stripe-cli", "Connect the Stripe Python SDK", "stripe-sdk"),
        ],
    )
    async def test_the_card_follows_the_users_words_not_the_id_the_agent_guessed(
        self, asked_for: str, request_text: str, shown: str
    ) -> None:
        """Regression: activate_integration('github') and ('stripe-sdk') showed the wrong card."""
        run_ids = {**CHAT_RUN, "user_request": request_text}
        with self._run_blocks(), _graph_run("ui", run_ids=run_ids) as writer:
            await request_integration_connection(asked_for, asked_for, _USER)

        cards = [
            frame["integration_connection_required"]["integration_id"]
            for frame in (c.args[0] for c in writer.call_args_list)
            if "integration_connection_required" in frame
        ]
        assert cards == [shown]
