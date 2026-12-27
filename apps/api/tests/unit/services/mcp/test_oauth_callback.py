"""Unit tests for app.services.mcp.oauth_callback.

The MCPClient and the OAuth flow functions are the seam: every test hands the
service a mock client, patches the flow, and asserts what it did with them and
what it handed back to the route.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.log_tags import LogTag
from app.db.repositories.errors import RepositoryError
from app.services.mcp.oauth_callback import (
    KNOWN_OAUTH_ERRORS,
    ProviderError,
    ScopeRetry,
    complete_oauth,
    resolve_provider_error,
    sanitized_error_code,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import IntegrationConnected
from tests.helpers import captured_wide_event

pytestmark = pytest.mark.unit

MODULE = "app.services.mcp.oauth_callback"
STATUS_MODULE = "app.services.integrations.user_integration_status"
INTEGRATION_ID = "agentmail"
ISSUER = "https://auth.example.com"
REDIRECT_URI = "http://api/api/v1/mcp/oauth/callback"
REDIRECT_PATH = "/integrations"
USER_ID = "507f1f77bcf86cd799439011"


def _client() -> MagicMock:
    client = MagicMock()
    client.token_store = MagicMock()
    client.token_store.clear_excluded_scopes = AsyncMock()
    return client


@pytest.fixture(autouse=True)
def build_scope_retry_url() -> Iterator[AsyncMock]:
    with patch(
        f"{MODULE}.build_scope_retry_url", new_callable=AsyncMock, return_value=None
    ) as mock:
        yield mock


@pytest.fixture(autouse=True)
def handle_oauth_callback() -> Iterator[AsyncMock]:
    with patch(f"{MODULE}.handle_oauth_callback", new_callable=AsyncMock) as mock:
        yield mock


async def _resolve(
    client: MagicMock, error: str, error_description: str | None = "desc"
) -> ScopeRetry | ProviderError:
    return await resolve_provider_error(
        client,
        integration_id=INTEGRATION_ID,
        redirect_uri=REDIRECT_URI,
        redirect_path=REDIRECT_PATH,
        error=error,
        error_description=error_description,
    )


class TestResolveProviderError:
    async def test_invalid_scope_with_a_retry_url_sends_the_browser_back_through_auth(
        self, build_scope_retry_url: AsyncMock
    ):
        client = _client()
        build_scope_retry_url.return_value = "https://provider/authorize?scope=less"

        outcome = await _resolve(client, "invalid_scope", "scope user:org:read rejected")

        assert outcome == ScopeRetry(url="https://provider/authorize?scope=less")
        build_scope_retry_url.assert_awaited_once_with(
            client.token_store,
            INTEGRATION_ID,
            "scope user:org:read rejected",
            REDIRECT_URI,
            REDIRECT_PATH,
        )
        # The exclusions are what the retry relies on — they must survive it.
        client.token_store.clear_excluded_scopes.assert_not_awaited()

    async def test_invalid_scope_without_a_retry_url_falls_through_to_the_error(self):
        client = _client()

        outcome = await _resolve(client, "invalid_scope")

        assert outcome == ProviderError(code="invalid_scope")
        client.token_store.clear_excluded_scopes.assert_awaited_once_with(INTEGRATION_ID)

    async def test_retry_build_failure_falls_through_and_is_recorded(
        self, build_scope_retry_url: AsyncMock
    ):
        client = _client()
        build_scope_retry_url.side_effect = RuntimeError("redis down")

        async with captured_wide_event() as event:
            outcome = await _resolve(client, "invalid_scope", "scope rejected")

        assert outcome == ProviderError(code="invalid_scope")
        client.token_store.clear_excluded_scopes.assert_awaited_once_with(INTEGRATION_ID)
        assert event["warnings"] == [
            {
                "msg": f"{LogTag.MCP} OAuth error returned by provider",
                "integration_id": INTEGRATION_ID,
                "oauth_error": "invalid_scope",
                "oauth_error_description": "scope rejected",
            },
            {
                "msg": f"{LogTag.MCP} Scope retry URL build failed",
                "integration_id": INTEGRATION_ID,
                "error_type": "RuntimeError",
            },
        ]

    async def test_clear_excluded_scopes_failure_still_returns_the_error(self):
        client = _client()
        client.token_store.clear_excluded_scopes = AsyncMock(side_effect=ConnectionError("redis"))

        async with captured_wide_event() as event:
            outcome = await _resolve(client, "access_denied", None)

        assert outcome == ProviderError(code="access_denied")
        assert event["warnings"] == [
            {
                "msg": f"{LogTag.MCP} OAuth error returned by provider",
                "integration_id": INTEGRATION_ID,
                "oauth_error": "access_denied",
                "oauth_error_description": None,
            },
            {
                "msg": f"{LogTag.MCP} Failed to clear excluded scopes",
                "integration_id": INTEGRATION_ID,
                "error_type": "ConnectionError",
            },
        ]

    async def test_server_error_is_renamed_for_the_frontend(self):
        client = _client()

        outcome = await _resolve(client, "server_error")

        assert outcome == ProviderError(code="oauth_server_error")
        client.token_store.clear_excluded_scopes.assert_awaited_once_with(INTEGRATION_ID)

    @pytest.mark.parametrize(
        "error", sorted(KNOWN_OAUTH_ERRORS - {"server_error", "invalid_scope"})
    )
    async def test_known_provider_errors_pass_through_unchanged(
        self, error: str, build_scope_retry_url: AsyncMock
    ):
        client = _client()

        outcome = await _resolve(client, error)

        assert outcome == ProviderError(code=error)
        build_scope_retry_url.assert_not_awaited()
        client.token_store.clear_excluded_scopes.assert_awaited_once_with(INTEGRATION_ID)

    def test_the_known_error_set_is_the_oauth_spec_list(self):
        assert {
            "access_denied",
            "invalid_request",
            "unauthorized_client",
            "unsupported_response_type",
            "invalid_scope",
            "server_error",
            "temporarily_unavailable",
        } == KNOWN_OAUTH_ERRORS

    async def test_unknown_provider_error_becomes_authorization_failed(
        self, build_scope_retry_url: AsyncMock
    ):
        client = _client()

        outcome = await _resolve(client, "some_vendor_specific_code")

        assert outcome == ProviderError(code="authorization_failed")
        build_scope_retry_url.assert_not_awaited()

    async def test_the_provider_error_is_recorded_on_the_wide_event(self):
        client = _client()

        async with captured_wide_event() as event:
            await _resolve(client, "access_denied", "User denied access")

        assert event["warnings"] == [
            {
                "msg": f"{LogTag.MCP} OAuth error returned by provider",
                "integration_id": INTEGRATION_ID,
                "oauth_error": "access_denied",
                "oauth_error_description": "User denied access",
            }
        ]


class TestSanitizedErrorCode:
    @pytest.mark.parametrize(
        ("exc", "code"),
        [
            (ValueError("Invalid state token"), "invalid_state"),
            (ValueError("OAuth STATE mismatch"), "invalid_state"),
            (RuntimeError("token exchange failed: 401"), "token_exchange_failed"),
            (RuntimeError("Token endpoint rejected the code"), "token_exchange_failed"),
            (RuntimeError("OAuth discovery failed"), "discovery_failed"),
            (RuntimeError("Discovery document unreachable"), "discovery_failed"),
            (RuntimeError("connection reset by peer"), "connection_failed"),
            (RuntimeError(""), "connection_failed"),
        ],
    )
    def test_maps_the_exception_message_to_a_generic_code(self, exc: Exception, code: str):
        assert sanitized_error_code(exc) == code

    def test_state_wins_over_token_and_discovery(self):
        # "state" is checked first: a state-token failure is an invalid_state,
        # not a token exchange failure.
        assert sanitized_error_code(ValueError("state token discovery")) == "invalid_state"

    def test_token_wins_over_discovery(self):
        assert sanitized_error_code(ValueError("token discovery")) == "token_exchange_failed"


class TestCompleteOauth:
    @pytest.fixture(autouse=True)
    def connected_before(self):
        with patch(f"{MODULE}.user_integration_repository") as repo:
            repo.has_connected_before = AsyncMock(return_value=False)
            yield repo.has_connected_before

    async def _complete(self, client: MagicMock) -> None:
        await complete_oauth(
            client,
            user_id=USER_ID,
            integration_id=INTEGRATION_ID,
            code="auth-code",
            state_token="state-token",
            redirect_uri=REDIRECT_URI,
            response_issuer=ISSUER,
        )

    async def test_exchanges_the_code_with_the_clients_store_and_connect(
        self, handle_oauth_callback: AsyncMock
    ):
        client = _client()

        with (
            patch(f"{MODULE}.invalidate_user_integration_caches", new_callable=AsyncMock),
            patch(f"{MODULE}.capture"),
        ):
            await self._complete(client)

        handle_oauth_callback.assert_awaited_once_with(
            client.token_store,
            integration_id=INTEGRATION_ID,
            code="auth-code",
            state="state-token",
            redirect_uri=REDIRECT_URI,
            connect_after_oauth=client.connect_after_oauth,
            response_issuer=ISSUER,
        )
        client.token_store.clear_excluded_scopes.assert_awaited_once_with(INTEGRATION_ID)

    async def test_invalidates_the_user_caches_and_captures_the_event(self):
        client = _client()

        with (
            patch(
                f"{MODULE}.invalidate_user_integration_caches", new_callable=AsyncMock
            ) as invalidate,
            patch(f"{MODULE}.capture") as capture,
        ):
            await self._complete(client)

        invalidate.assert_awaited_once_with(USER_ID)
        capture.assert_called_once_with(
            UserId(USER_ID),
            IntegrationConnected(
                integration_id=INTEGRATION_ID, connection_method="oauth", is_reconnect=False
            ),
        )

    async def test_a_reconnect_of_an_integration_connected_before_is_marked(self, connected_before):
        connected_before.side_effect = lambda user_id, integration_id: (
            (user_id, integration_id) == (USER_ID, INTEGRATION_ID)
        )

        with (
            patch(f"{MODULE}.invalidate_user_integration_caches", new_callable=AsyncMock),
            patch(f"{MODULE}.capture") as capture,
        ):
            await self._complete(_client())

        assert capture.call_args.args[1].is_reconnect is True

    async def test_an_unreadable_connection_history_does_not_fail_the_connect(
        self, connected_before, handle_oauth_callback: AsyncMock
    ):
        """Whether it is a reconnect is analytics; the user's connect must not hinge on it."""
        connected_before.side_effect = RepositoryError("db down")
        client = _client()

        with (
            patch(f"{MODULE}.invalidate_user_integration_caches", new_callable=AsyncMock),
            patch(f"{MODULE}.capture") as capture,
            patch(f"{STATUS_MODULE}.log") as status_log,
        ):
            await self._complete(client)

        handle_oauth_callback.assert_awaited_once()
        capture.assert_called_once_with(
            UserId(USER_ID),
            IntegrationConnected(
                integration_id=INTEGRATION_ID, connection_method="oauth", is_reconnect=None
            ),
        )
        assert status_log.warning.call_args.kwargs["integration_id"] == INTEGRATION_ID

    async def test_clear_excluded_scopes_failure_does_not_fail_the_connect(self):
        client = _client()
        client.token_store.clear_excluded_scopes = AsyncMock(side_effect=TimeoutError("redis"))

        with (
            patch(
                f"{MODULE}.invalidate_user_integration_caches", new_callable=AsyncMock
            ) as invalidate,
            patch(f"{MODULE}.capture") as capture,
        ):
            async with captured_wide_event() as event:
                await self._complete(client)

        invalidate.assert_awaited_once_with(USER_ID)
        capture.assert_called_once_with(
            UserId(USER_ID),
            IntegrationConnected(
                integration_id=INTEGRATION_ID, connection_method="oauth", is_reconnect=False
            ),
        )
        assert event["warnings"] == [
            {
                "msg": f"{LogTag.MCP} Failed to clear excluded scopes after OAuth success",
                "integration_id": INTEGRATION_ID,
                "error_type": "TimeoutError",
            }
        ]

    async def test_a_failed_exchange_propagates_before_any_bookkeeping(
        self, handle_oauth_callback: AsyncMock
    ):
        client = _client()
        handle_oauth_callback.side_effect = ValueError("Invalid state token")

        with (
            patch(
                f"{MODULE}.invalidate_user_integration_caches", new_callable=AsyncMock
            ) as invalidate,
            patch(f"{MODULE}.capture") as capture,
            pytest.raises(ValueError, match="Invalid state token"),
        ):
            await self._complete(client)

        client.token_store.clear_excluded_scopes.assert_not_awaited()
        invalidate.assert_not_awaited()
        capture.assert_not_called()
