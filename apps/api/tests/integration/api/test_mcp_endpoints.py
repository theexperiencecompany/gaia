"""Integration tests for MCP API endpoints."""

from collections.abc import Callable, Iterator
import time
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI
import httpx
import pytest

from app.config.settings import settings
from app.db.repositories.local_credentials import local_credentials_repository
from app.db.repositories.users import user_repository
from app.models.auth_models import LocalCredentialDocument
from app.models.user_models import UserDocument
from app.services.mcp.mcp_token_store import (
    MCPTokenStore,
    bind_oauth_state_to_browser,
    oauth_browser_cookie,
)
from app.utils import local_auth_utils
from app.utils.local_auth_utils import LOCAL_SESSION_COOKIE, issue_session_token
from shared.py.ids import new_object_id
from tests.conftest import FAKE_USER
from tests.helpers import hostile_jwts, last_await

# ---------------------------------------------------------------------------
# Shared payload builders
# ---------------------------------------------------------------------------


def _make_resolved_integration(
    server_url: str = "http://mcp-server.test",  # NOSONAR
    requires_auth: bool = False,
    auth_type: str = "oauth",
):
    """Build a mock ResolvedIntegration object."""
    mock_resolved = MagicMock()
    mock_resolved.name = "Test Integration"
    mock_resolved.mcp_config = MagicMock()
    mock_resolved.mcp_config.server_url = server_url
    mock_resolved.mcp_config.requires_auth = requires_auth
    mock_resolved.mcp_config.auth_type = auth_type
    return mock_resolved


def _make_mcp_client(
    probe_result: dict | None = None,
    connect_tools: list | None = None,
):
    """Build a mock MCPClient instance."""
    client = MagicMock()
    client.probe_connection = AsyncMock(
        return_value=probe_result or {"requires_auth": False, "error": None}
    )
    client.connect = AsyncMock(return_value=connect_tools or [MagicMock(name="tool_a")])
    client.update_integration_auth_status = AsyncMock()
    return client


# ---------------------------------------------------------------------------
# Test: POST /api/v1/mcp/test/{integration_id}
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestMCPTestConnectionEndpoint:
    """Tests for POST /api/v1/mcp/test/{integration_id}."""

    @patch(
        "app.api.v1.endpoints.mcp.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.invalidate_user_integration_caches",
        new_callable=AsyncMock,
    )
    async def test_connect_mcp_endpoint_returns_connected(
        self,
        mock_invalidate,
        mock_resolve,
        mock_get_client,
        test_client,
    ):
        """POST /api/v1/mcp/test/{id} should return status=connected when probe succeeds."""
        mock_resolve.return_value = _make_resolved_integration(requires_auth=False)
        mock_client = _make_mcp_client(
            probe_result={"requires_auth": False, "error": None},
            connect_tools=[MagicMock(), MagicMock()],
        )
        mock_get_client.return_value = mock_client

        response = await test_client.post("/api/v1/mcp/test/my-integration")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "connected"
        assert data["tools_count"] == 2

    @patch(
        "app.api.v1.endpoints.mcp.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    async def test_connect_mcp_endpoint_returns_404_for_unknown_integration(
        self,
        mock_resolve,
        mock_get_client,
        test_client,
    ):
        """POST /api/v1/mcp/test/{id} should return 404 when integration not found."""
        mock_resolve.return_value = None  # integration does not exist
        mock_get_client.return_value = _make_mcp_client()

        response = await test_client.post("/api/v1/mcp/test/nonexistent-integration")

        assert response.status_code == 404

    @patch(
        "app.api.v1.endpoints.mcp.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    async def test_connect_mcp_endpoint_returns_404_when_no_mcp_config(
        self,
        mock_resolve,
        mock_get_client,
        test_client,
    ):
        """POST /api/v1/mcp/test/{id} returns 404 when resolved integration has no mcp_config."""
        resolved = MagicMock()
        resolved.mcp_config = None  # no MCP config on this integration
        mock_resolve.return_value = resolved
        mock_get_client.return_value = _make_mcp_client()

        response = await test_client.post("/api/v1/mcp/test/integration-without-mcp")

        assert response.status_code == 404

    @patch(
        "app.api.v1.endpoints.mcp.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    async def test_connect_mcp_endpoint_returns_failed_on_probe_error(
        self,
        mock_resolve,
        mock_get_client,
        test_client,
    ):
        """POST /api/v1/mcp/test/{id} should return status=failed when probe has error."""
        mock_resolve.return_value = _make_resolved_integration()
        mock_client = _make_mcp_client(
            probe_result={"requires_auth": False, "error": "Connection refused"}
        )
        mock_get_client.return_value = mock_client

        response = await test_client.post("/api/v1/mcp/test/broken-integration")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "failed"
        assert "error" in data

    @patch(
        "app.api.v1.endpoints.mcp.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    async def test_connect_mcp_endpoint_returns_requires_oauth(
        self,
        mock_resolve,
        mock_get_client,
        test_client,
    ):
        """POST /api/v1/mcp/test/{id} returns status=requires_oauth when probe needs auth."""
        mock_resolve.return_value = _make_resolved_integration(requires_auth=True)
        mock_client = _make_mcp_client(
            probe_result={
                "requires_auth": True,
                "auth_type": "oauth",
                "error": None,
            },
        )
        mock_get_client.return_value = mock_client

        with patch(
            "app.api.v1.endpoints.mcp.build_oauth_auth_url",
            new_callable=AsyncMock,
            return_value="https://auth.provider.test/oauth/authorize?client_id=abc",
        ):
            response = await test_client.post("/api/v1/mcp/test/oauth-integration")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "requires_oauth"
        assert "oauth_url" in data
        assert data["oauth_url"].startswith("https://")

    @patch(
        "app.api.v1.endpoints.mcp.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.invalidate_user_integration_caches",
        new_callable=AsyncMock,
    )
    async def test_connect_mcp_endpoint_returns_failed_when_connect_raises(
        self,
        mock_invalidate,
        mock_resolve,
        mock_get_client,
        test_client,
    ):
        """POST /api/v1/mcp/test/{id} returns status=failed when connect() raises."""
        mock_resolve.return_value = _make_resolved_integration(requires_auth=False)
        mock_client = _make_mcp_client(probe_result={"requires_auth": False, "error": None})
        mock_client.connect = AsyncMock(side_effect=RuntimeError("Transport error"))
        mock_get_client.return_value = mock_client

        response = await test_client.post("/api/v1/mcp/test/unstable-integration")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "failed"
        assert "error" in data

    async def test_test_mcp_connection_requires_auth(self, unauthenticated_client):
        """POST /api/v1/mcp/test/{id} without auth must return 401."""
        response = await unauthenticated_client.post("/api/v1/mcp/test/some-integration")
        assert response.status_code == 401

    @patch(
        "app.api.v1.endpoints.mcp.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    async def test_connect_mcp_endpoint_calls_invalidate_cache_on_success(
        self,
        mock_resolve,
        mock_get_client,
        test_client,
        test_user,
    ):
        """On successful connect the endpoint must invalidate the MCP status cache."""
        mock_resolve.return_value = _make_resolved_integration(requires_auth=False)
        mock_client = _make_mcp_client(
            probe_result={"requires_auth": False, "error": None},
            connect_tools=[MagicMock()],
        )
        mock_get_client.return_value = mock_client

        with patch(
            "app.api.v1.endpoints.mcp.invalidate_user_integration_caches",
            new_callable=AsyncMock,
        ) as mock_invalidate:
            await test_client.post("/api/v1/mcp/test/cache-check-integration")
            mock_invalidate.assert_awaited_once_with(str(test_user.user_id))


# ---------------------------------------------------------------------------
# Test: GET /api/v1/mcp/oauth/callback
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestMCPOAuthCallbackEndpoint:
    """Tests for GET /api/v1/mcp/oauth/callback."""

    @pytest.fixture(autouse=True)
    def state_owner(self):
        with patch(
            "app.api.v1.endpoints.mcp.resolve_oauth_state_owner",
            new_callable=AsyncMock,
            return_value=FAKE_USER.user_id,
        ):
            yield

    @pytest.fixture(autouse=True)
    def first_connection(self):
        with patch(
            "app.services.mcp.oauth_callback.user_integration_repository.has_connected_before",
            new_callable=AsyncMock,
            return_value=False,
        ):
            yield

    @pytest.fixture(autouse=True)
    def exchange(self):
        with patch(
            "app.services.mcp.oauth_callback.handle_oauth_callback", new_callable=AsyncMock
        ) as mock:
            yield mock

    @patch(
        "app.api.v1.endpoints.mcp.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.mcp.oauth_callback.invalidate_user_integration_caches",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.get_frontend_url",
        return_value="http://frontend.test",  # NOSONAR
    )
    async def test_mcp_oauth_callback_success_redirects(
        self,
        mock_frontend_url,
        mock_invalidate,
        mock_resolve,
        mock_get_client,
        test_client,
    ):
        """GET /api/v1/mcp/oauth/callback?code=X&state=Y should redirect on success."""
        mock_resolve.return_value = _make_resolved_integration()
        mock_resolve.return_value.name = "My MCP Integration"

        mock_client = _make_mcp_client()
        mock_client.token_store = MagicMock()
        mock_client.token_store.clear_excluded_scopes = AsyncMock()
        mock_get_client.return_value = mock_client

        # state format: "token:integration_id:redirect_path"
        state = "csrf-token-abc:test-integration:/integrations"
        response = await test_client.get(
            "/api/v1/mcp/oauth/callback",
            params={"code": "auth-code-xyz", "state": state},
            follow_redirects=False,
        )

        # Endpoint returns a RedirectResponse (3xx)
        assert response.status_code in (302, 307)
        location = response.headers.get("location", "")
        assert "status=connected" in location
        assert "test-integration" in location

    @patch(
        "app.api.v1.endpoints.mcp.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.get_frontend_url",
        return_value="http://frontend.test",  # NOSONAR
    )
    async def test_mcp_oauth_callback_error_from_provider_redirects_with_error(
        self,
        mock_frontend_url,
        mock_get_client,
        test_client,
    ):
        """GET /api/v1/mcp/oauth/callback with error param should redirect with error code."""
        mock_client = MagicMock()
        mock_client.token_store = MagicMock()
        mock_client.token_store.clear_excluded_scopes = AsyncMock()
        mock_get_client.return_value = mock_client

        state = "token-abc:my-integration:/integrations"
        response = await test_client.get(
            "/api/v1/mcp/oauth/callback",
            params={
                "state": state,
                "error": "access_denied",
                "error_description": "User denied access",
            },
            follow_redirects=False,
        )

        assert response.status_code in (302, 307)
        location = response.headers.get("location", "")
        assert "status=failed" in location
        assert "access_denied" in location

    @patch(
        "app.api.v1.endpoints.mcp.get_frontend_url",
        return_value="http://frontend.test",  # NOSONAR
    )
    async def test_mcp_oauth_callback_invalid_state_format_redirects_with_error(
        self,
        mock_frontend_url,
        test_client,
    ):
        """GET /api/v1/mcp/oauth/callback with a malformed state redirects to error page."""
        # State with too few segments (missing integration_id)
        response = await test_client.get(
            "/api/v1/mcp/oauth/callback",
            params={"state": "only-one-part", "code": "some-code"},
            follow_redirects=False,
        )

        assert response.status_code in (302, 307)
        location = response.headers.get("location", "")
        assert "invalid_state" in location

    @patch(
        "app.api.v1.endpoints.mcp.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.get_frontend_url",
        return_value="http://frontend.test",  # NOSONAR
    )
    async def test_mcp_oauth_callback_missing_code_redirects_with_error(
        self,
        mock_frontend_url,
        mock_get_client,
        test_client,
    ):
        """GET /api/v1/mcp/oauth/callback without code param should redirect with missing_code."""
        mock_get_client.return_value = MagicMock()

        state = "token-xyz:my-integration:/integrations"
        response = await test_client.get(
            "/api/v1/mcp/oauth/callback",
            params={"state": state},
            # no 'code' query param
            follow_redirects=False,
        )

        assert response.status_code in (302, 307)
        location = response.headers.get("location", "")
        assert "missing_code" in location

    async def test_mcp_oauth_callback_missing_state_returns_422(self, test_client):
        """GET /api/v1/mcp/oauth/callback without required 'state' param returns 422."""
        response = await test_client.get(
            "/api/v1/mcp/oauth/callback",
            params={"code": "auth-code-only"},  # 'state' is required by Query(...)
        )
        assert response.status_code == 422

    @patch(
        "app.api.v1.endpoints.mcp.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.get_frontend_url",
        return_value="http://frontend.test",  # NOSONAR
    )
    async def test_mcp_oauth_callback_handle_failure_redirects_with_error(
        self,
        mock_frontend_url,
        mock_resolve,
        mock_get_client,
        test_client,
        exchange,
    ):
        """GET /api/v1/mcp/oauth/callback redirects to error page when handle_oauth_callback raises."""
        mock_resolve.return_value = _make_resolved_integration()
        mock_resolve.return_value.name = "Failing Integration"

        mock_client = _make_mcp_client()
        exchange.side_effect = ValueError("Invalid state token")
        mock_get_client.return_value = mock_client

        state = "bad-token:failing-integration:/integrations"
        response = await test_client.get(
            "/api/v1/mcp/oauth/callback",
            params={"code": "some-code", "state": state},
            follow_redirects=False,
        )

        assert response.status_code in (302, 307)
        location = response.headers.get("location", "")
        # The endpoint maps "state" errors to "invalid_state" error code
        assert "status=failed" in location
        assert "invalid_state" in location

    @patch(
        "app.api.v1.endpoints.mcp.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.mcp.oauth_callback.invalidate_user_integration_caches",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.get_frontend_url",
        return_value="http://frontend.test",  # NOSONAR
    )
    async def test_mcp_oauth_callback_uses_default_redirect_path(
        self,
        mock_frontend_url,
        mock_invalidate,
        mock_resolve,
        mock_get_client,
        test_client,
    ):
        """Redirect path defaults to /integrations when not included in state."""
        mock_resolve.return_value = _make_resolved_integration()
        mock_resolve.return_value.name = "Some Integration"

        mock_client = _make_mcp_client()
        mock_client.token_store = MagicMock()
        mock_client.token_store.clear_excluded_scopes = AsyncMock()
        mock_get_client.return_value = mock_client

        # State without redirect_path (only two parts)
        state = "token-xyz:some-integration"
        response = await test_client.get(
            "/api/v1/mcp/oauth/callback",
            params={"code": "auth-code", "state": state},
            follow_redirects=False,
        )

        assert response.status_code in (302, 307)
        location = response.headers.get("location", "")
        # Default redirect path is /integrations
        assert "/integrations" in location

    @patch(
        "app.api.v1.endpoints.mcp.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.get_frontend_url",
        return_value="http://frontend.test",  # NOSONAR
    )
    async def test_mcp_oauth_callback_server_error_mapped_to_oauth_server_error(
        self,
        mock_frontend_url,
        mock_get_client,
        test_client,
    ):
        """OAuth 'server_error' from provider is remapped to 'oauth_server_error' code."""
        mock_client = MagicMock()
        mock_client.token_store = MagicMock()
        mock_client.token_store.clear_excluded_scopes = AsyncMock()
        mock_get_client.return_value = mock_client

        state = "token:some-integration:/integrations"
        response = await test_client.get(
            "/api/v1/mcp/oauth/callback",
            params={
                "state": state,
                "error": "server_error",
                "error_description": "Internal server error at provider",
            },
            follow_redirects=False,
        )

        assert response.status_code in (302, 307)
        location = response.headers.get("location", "")
        assert "oauth_server_error" in location

    @patch(
        "app.api.v1.endpoints.mcp.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.get_frontend_url",
        return_value="http://frontend.test",  # NOSONAR
    )
    async def test_mcp_oauth_callback_unknown_error_uses_generic_code(
        self,
        mock_frontend_url,
        mock_get_client,
        test_client,
    ):
        """Unknown OAuth error codes from provider fall back to 'authorization_failed'."""
        mock_client = MagicMock()
        mock_client.token_store = MagicMock()
        mock_client.token_store.clear_excluded_scopes = AsyncMock()
        mock_get_client.return_value = mock_client

        state = "token:some-integration:/integrations"
        response = await test_client.get(
            "/api/v1/mcp/oauth/callback",
            params={
                "state": state,
                "error": "some_bizarre_provider_specific_error",
            },
            follow_redirects=False,
        )

        assert response.status_code in (302, 307)
        location = response.headers.get("location", "")
        assert "authorization_failed" in location

    # OAuth state validation tests, mocked at the Redis/HTTP client boundary so
    # the endpoint's own state-validation logic in mcp_oauth_callback is exercised.

    @patch(
        "app.api.v1.endpoints.mcp.get_frontend_url",
        return_value="http://frontend.test",
    )
    async def test_mcp_oauth_callback_invalid_state_param_redirects_with_invalid_state(
        self,
        mock_frontend_url,
        test_client,
    ):
        """GET /api/v1/mcp/oauth/callback with a structurally invalid state redirects to error."""
        # State with only one segment (no colon) – structurally invalid
        invalid_state = "completelynocolonsatall"
        response = await test_client.get(
            "/api/v1/mcp/oauth/callback",
            params={"state": invalid_state, "code": "some-code"},
            follow_redirects=False,
        )

        assert response.status_code in (302, 307)
        location = response.headers.get("location", "")
        assert "invalid_state" in location, (
            f"Expected 'invalid_state' in redirect location, got: {location}"
        )
        assert "status=failed" in location

    @patch(
        "app.api.v1.endpoints.mcp.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.get_frontend_url",
        return_value="http://frontend.test",
    )
    async def test_mcp_oauth_callback_expired_state_token_redirects_with_invalid_state(
        self,
        mock_frontend_url,
        mock_resolve,
        mock_get_client,
        test_client,
        exchange,
    ):
        """GET /api/v1/mcp/oauth/callback with an expired (unknown) state token redirects to error."""
        mock_resolve.return_value = _make_resolved_integration()
        mock_resolve.return_value.name = "Test Integration"

        mock_client = _make_mcp_client()
        # Simulate what happens when Redis has expired the OAuth state key:
        # verify_oauth_state returns (False, None) → handle_oauth_callback raises
        exchange.side_effect = ValueError(
            "Invalid state token: state has expired or does not exist"
        )
        mock_get_client.return_value = mock_client

        state = "expired-or-unknown-token:test-integration:/integrations"
        response = await test_client.get(
            "/api/v1/mcp/oauth/callback",
            params={"code": "real-code", "state": state},
            follow_redirects=False,
        )

        assert response.status_code in (302, 307)
        location = response.headers.get("location", "")
        assert "status=failed" in location, (
            f"Expected 'status=failed' in redirect location, got: {location}"
        )
        assert "invalid_state" in location, (
            f"Expected 'invalid_state' error code in redirect location, got: {location}"
        )

    @patch(
        "app.api.v1.endpoints.mcp.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    @patch(
        "app.api.v1.endpoints.mcp.get_frontend_url",
        return_value="http://frontend.test",
    )
    async def test_mcp_oauth_callback_state_mismatch_redirects_with_invalid_state(
        self,
        mock_frontend_url,
        mock_resolve,
        mock_get_client,
        test_client,
        exchange,
    ):
        """GET /api/v1/mcp/oauth/callback with a mismatched state token redirects to error."""
        mock_resolve.return_value = _make_resolved_integration()
        mock_resolve.return_value.name = "Test Integration"

        mock_client = _make_mcp_client()
        exchange.side_effect = ValueError(
            "OAuth state mismatch: received token does not match stored state"
        )
        mock_get_client.return_value = mock_client

        state = "wrong-state-token:test-integration:/integrations"
        response = await test_client.get(
            "/api/v1/mcp/oauth/callback",
            params={"code": "some-code", "state": state},
            follow_redirects=False,
        )

        assert response.status_code in (302, 307)
        location = response.headers.get("location", "")
        assert "invalid_state" in location
        assert "status=failed" in location


# ---------------------------------------------------------------------------
# Test: the callback behind the real session middleware (self-host login)
# ---------------------------------------------------------------------------

_SESSION_SECRET = "mcp-callback-session-secret-" + "s" * 16  # pragma: allowlist secret
_SESSION_USER_ID = new_object_id()
_SESSION_TOKEN_VERSION = 2


@pytest.mark.integration
class TestMcpOAuthCallbackStateAuth:
    """The callback acts for the user its state was minted for, and only in a browser that started it.

    That is the owner's own session, or with no session (a chat app's connect link) the browser the
    link bound. Every other callback test stubs the owner lookup; these mint a real state.
    """

    @pytest.fixture
    def session_app(
        self, monkeypatch: pytest.MonkeyPatch, real_auth_app: Callable[[None], FastAPI]
    ) -> FastAPI:
        monkeypatch.setattr(settings, "AUTH_MODE", "local")
        monkeypatch.setattr(local_auth_utils, "_resolved_secret", _SESSION_SECRET)
        monkeypatch.setattr(
            local_credentials_repository,
            "get_by_user_id",
            AsyncMock(
                return_value=LocalCredentialDocument(
                    user_id=_SESSION_USER_ID,
                    password_hash="unused",  # pragma: allowlist secret
                    token_version=_SESSION_TOKEN_VERSION,
                )
            ),
        )
        monkeypatch.setattr(
            user_repository,
            "get",
            AsyncMock(
                return_value=UserDocument(id=_SESSION_USER_ID, email="self@host.test", name="Self")
            ),
        )
        return real_auth_app(None)

    @pytest.fixture
    def callback_seams(self) -> Iterator[tuple[AsyncMock, AsyncMock]]:
        client = _make_mcp_client()
        client.token_store = MagicMock(clear_excluded_scopes=AsyncMock())
        with (
            patch(
                "app.api.v1.endpoints.mcp.get_mcp_client",
                new_callable=AsyncMock,
                return_value=client,
            ) as get_client,
            patch(
                "app.api.v1.endpoints.mcp.IntegrationResolver.resolve",
                new_callable=AsyncMock,
                return_value=_make_resolved_integration(),
            ),
            patch(
                "app.services.mcp.oauth_callback.user_integration_repository.has_connected_before",
                new_callable=AsyncMock,
                return_value=False,
            ),
            patch(
                "app.services.mcp.oauth_callback.invalidate_user_integration_caches",
                new_callable=AsyncMock,
            ),
            patch(
                "app.services.mcp.oauth_callback.handle_oauth_callback", new_callable=AsyncMock
            ) as exchange,
            patch("app.api.v1.endpoints.mcp.get_frontend_url", return_value="http://frontend.test"),
        ):
            yield get_client, exchange

    async def _callback(
        self,
        app: FastAPI,
        state: str,
        session_token: str | None = None,
        browser_nonce: str | None = None,
    ) -> httpx.Response:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            if session_token is not None:
                client.cookies.set(LOCAL_SESSION_COOKIE, session_token)
            if browser_nonce is not None:
                client.cookies.set(oauth_browser_cookie("test-integration"), browser_nonce)
            return await client.get(
                "/api/v1/mcp/oauth/callback",
                params={"code": "auth-code", "state": f"{state}:test-integration:/integrations"},
                follow_redirects=False,
            )

    @pytest.mark.usefixtures("fake_redis")
    async def test_the_browser_bound_to_a_state_completes_it_with_no_session(
        self, session_app: FastAPI, callback_seams: tuple[AsyncMock, AsyncMock]
    ) -> None:
        get_client, exchange = callback_seams
        state = await MCPTokenStore(_SESSION_USER_ID).create_oauth_state("test-integration", "v")
        nonce = await bind_oauth_state_to_browser(state)

        response = await self._callback(session_app, state, browser_nonce=nonce)

        assert response.status_code == 307, response.text
        assert response.headers["location"].startswith(
            "http://frontend.test/integrations?id=test-integration&status=connected"
        )
        get_client.assert_awaited_once_with(user_id=_SESSION_USER_ID)
        assert last_await(exchange).kwargs["state"] == state

    @pytest.mark.usefixtures("fake_redis")
    async def test_the_browser_a_link_was_opened_in_completes_it_whoever_is_signed_in(
        self, session_app: FastAPI, callback_seams: tuple[AsyncMock, AsyncMock]
    ) -> None:
        """Someone with two GAIA accounts opens one's connect link while signed in to the other."""
        get_client, _ = callback_seams
        owner = new_object_id()
        state = await MCPTokenStore(owner).create_oauth_state("test-integration", "v")
        nonce = await bind_oauth_state_to_browser(state)
        session = await issue_session_token(_SESSION_USER_ID, _SESSION_TOKEN_VERSION)

        response = await self._callback(session_app, state, session, nonce)

        assert "status=connected" in response.headers["location"]
        get_client.assert_awaited_once_with(user_id=owner)

    @pytest.mark.usefixtures("fake_redis")
    async def test_the_owners_own_session_completes_it(
        self, session_app: FastAPI, callback_seams: tuple[AsyncMock, AsyncMock]
    ) -> None:
        get_client, _ = callback_seams
        state = await MCPTokenStore(_SESSION_USER_ID).create_oauth_state("test-integration", "v")
        session = await issue_session_token(_SESSION_USER_ID, _SESSION_TOKEN_VERSION)

        response = await self._callback(session_app, state, session)

        assert response.status_code == 307, response.text
        assert "status=connected" in response.headers["location"]
        get_client.assert_awaited_once_with(user_id=_SESSION_USER_ID)

    @pytest.mark.usefixtures("fake_redis")
    async def test_a_browser_signed_in_as_someone_else_is_refused(
        self, session_app: FastAPI, callback_seams: tuple[AsyncMock, AsyncMock]
    ) -> None:
        """The phishing case: someone else's provider link, opened by a signed-in victim."""
        get_client, exchange = callback_seams
        state = await MCPTokenStore(new_object_id()).create_oauth_state("test-integration", "v")
        session = await issue_session_token(_SESSION_USER_ID, _SESSION_TOKEN_VERSION)

        response = await self._callback(session_app, state, session)

        assert "error=wrong_browser" in response.headers["location"]
        get_client.assert_not_awaited()
        exchange.assert_not_awaited()

    @pytest.mark.usefixtures("fake_redis")
    async def test_a_browser_with_no_session_and_no_binding_is_refused(
        self, session_app: FastAPI, callback_seams: tuple[AsyncMock, AsyncMock]
    ) -> None:
        get_client, exchange = callback_seams
        state = await MCPTokenStore(new_object_id()).create_oauth_state("test-integration", "v")

        response = await self._callback(session_app, state)

        assert "error=wrong_browser" in response.headers["location"]
        exchange.assert_not_awaited()

    @pytest.mark.usefixtures("fake_redis")
    @pytest.mark.parametrize("kind", [*sorted(hostile_jwts({}, "s")), "no_session"])
    async def test_an_unknown_state_never_exchanges_the_code(
        self, session_app: FastAPI, callback_seams: tuple[AsyncMock, AsyncMock], kind: str
    ) -> None:
        get_client, exchange = callback_seams
        claims = {
            "sub": _SESSION_USER_ID,
            "ver": _SESSION_TOKEN_VERSION,
            "exp": int(time.time()) + 3600,
        }
        session = None if kind == "no_session" else hostile_jwts(claims, _SESSION_SECRET)[kind]

        response = await self._callback(session_app, "never-minted", session)

        assert response.status_code == 307, response.text
        assert "error=expired_state" in response.headers["location"]
        get_client.assert_not_awaited()
        exchange.assert_not_awaited()
