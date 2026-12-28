"""Unit tests for OAuth API endpoints.

Tests the OAuth endpoints with mocked WorkOS client and service layer
to verify routing, status codes, redirects, and cookie handling.
"""

from collections.abc import Iterator
import hashlib
from typing import Literal
from unittest.mock import AsyncMock, MagicMock, call, patch

from fastapi import BackgroundTasks, HTTPException
from httpx import AsyncClient
from prometheus_client import REGISTRY
import pytest
from workos.types.user_management import Impersonator

from app.api.v1.endpoints.oauth import (
    _consume_login_state,
    _get_and_delete_mobile_redirect,
    _store_login_state,
    _validate_mobile_redirect,
)
from app.config.settings import settings
from app.constants import auth
from app.constants.auth import (
    MOBILE_CONNECT_RETURN_PATH,
    MOBILE_DEEP_LINK,
    WOS_SESSION_COOKIE,
    WOS_SESSION_MAX_AGE_SECONDS,
)
from app.constants.cache import LOGIN_STATE_TTL
from app.constants.integrations import AccountConnectOutcome
from app.constants.log_tags import LogTag
from app.models import oauth_models
from app.models.integration_models import IntegrationAccount
from app.models.oauth_models import OAuthStateData
from app.services.integrations.integration_account_lifecycle import AccountConnected
from app.services.oauth.composio_callback import ConnectionCompleted, ConnectionRejected
from app.services.oauth.metrics import (
    OAUTH_CALLBACK_TOTAL,
    OAuthCallbackOutcome,
    OAuthFlow,
    create_oauth_callback_series,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import IntegrationConnected
from tests.helpers import last_await, series_labels, session_set_cookies

OAUTH_BASE = "/api/v1/oauth"
FRONTEND = settings.FRONTEND_URL
RejectionReason = Literal["account_not_found", "user_missing", "config_missing", "user_mismatch"]
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
WEB_LOGIN_NONCE = "browser-nonce"


def _web_nonce_headers() -> dict[str, str]:
    """Return the cookie the browser that started the sign-in under state xyz carries."""
    return {"cookie": f"{auth.LOGIN_BROWSER_COOKIE}_xyz={WEB_LOGIN_NONCE}"}


def _web_login_state_json(return_url: str = "", nonce: str = WEB_LOGIN_NONCE) -> str:
    """Return what a web sign-in keeps under its state."""
    return oauth_models.WebLoginState(
        return_url=return_url, browser_proof=hashlib.sha256(nonce.encode()).hexdigest()
    ).model_dump_json()


def _callbacks(flow: str, outcome: str) -> float:
    labels = {"flow": flow, "outcome": outcome}
    return REGISTRY.get_sample_value("gaia_oauth_callback_total", labels) or 0.0


def _oauth_ns(log_mock: MagicMock) -> dict:
    """Fields folded onto the oauth wide-event namespace."""
    fields: dict = {}
    for c in log_mock.set_ns.call_args_list:
        if c.args and c.args[0] == "oauth":
            fields.update(c.kwargs)
    return fields


PICTURE_URL = "https://cdn.example/avatar.png"
#: What every callback stores for _mock_auth_response(picture_url=PICTURE_URL): name, email, picture.
STORED_PROFILE = ("Test User", "test@example.com", PICTURE_URL)


def _mock_auth_response(
    email: str = "test@example.com",
    first_name: str = "Test",
    last_name: str = "User",
    picture_url: str | None = None,
    sealed_session: str = "sealed_token_abc",
    access_token: str = "access_token_abc",
) -> MagicMock:
    """Build a fake WorkOS authenticate_with_code response."""
    user = MagicMock()
    user.email = email
    user.first_name = first_name
    user.last_name = last_name
    user.profile_picture_url = picture_url
    resp = MagicMock()
    resp.user = user
    resp.sealed_session = sealed_session
    resp.access_token = access_token
    resp.authentication_method = "GoogleOAuth"
    resp.impersonator = None
    return resp


# ---------------------------------------------------------------------------
# GET /oauth/client-metadata.json
# ---------------------------------------------------------------------------


# What recording a first-time account returns: a new connect, not a reconnect.
NEW_ACCOUNT = AccountConnected(
    account=IntegrationAccount(id="acc1", connected_account_id="acc1", label="me@gmail.com"),
    primary_changed=True,
    outcome=AccountConnectOutcome.ADDED,
)


@pytest.fixture
def stubbed_oauth_side_effects():
    """Patch the callback's fire-and-forget side effects no test asserts."""
    with (
        patch("app.services.oauth.composio_callback.capture"),
        patch(
            "app.services.oauth.composio_callback.handle_oauth_connection",
            new_callable=AsyncMock,
            return_value=NEW_ACCOUNT,
        ),
    ):
        yield


class TestClientMetadata:
    """GET /api/v1/oauth/client-metadata.json."""

    @patch(
        "app.api.v1.endpoints.oauth.get_api_base_url",
        return_value="https://api.test.com",
    )
    async def test_client_metadata_success(self, mock_base: MagicMock, client: AsyncClient):
        response = await client.get(f"{OAUTH_BASE}/client-metadata.json")
        assert response.status_code == 200
        data = response.json()
        assert data["client_name"] == "GAIA"
        assert "client_id" in data
        assert "redirect_uris" in data
        assert data["token_endpoint_auth_method"] == "none"
        assert data["client_id"] == "https://api.test.com/api/v1/oauth/client-metadata.json"
        assert data["client_uri"] == "https://api.test.com"
        assert data["logo_uri"] == "https://api.test.com/static/logo.png"


# ---------------------------------------------------------------------------
# GET /oauth/login/workos
# ---------------------------------------------------------------------------


class TestLoginWorkOS:
    """GET /api/v1/oauth/login/workos."""

    @patch("app.api.v1.endpoints.oauth.redis_cache")
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    async def test_login_workos_redirect(
        self,
        mock_workos: MagicMock,
        mock_redis: MagicMock,
        client: AsyncClient,
    ):
        mock_workos.return_value.user_management.get_authorization_url.return_value = (
            "https://workos.example.com/auth"
        )
        mock_redis.client = AsyncMock()
        response = await client.get(f"{OAUTH_BASE}/login/workos", follow_redirects=False)
        assert response.status_code == 307
        assert "workos.example.com" in response.headers["location"]

    @patch("app.api.v1.endpoints.oauth.redis_cache")
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    async def test_login_workos_with_return_url(
        self,
        mock_workos: MagicMock,
        mock_redis: MagicMock,
        client: AsyncClient,
    ):
        mock_workos.return_value.user_management.get_authorization_url.return_value = (
            "https://workos.example.com/auth"
        )
        mock_redis.client = AsyncMock()
        with patch("app.api.v1.endpoints.oauth.secrets.token_urlsafe", return_value="fixedstate"):
            response = await client.get(
                f"{OAUTH_BASE}/login/workos?return_url=/dashboard",
                follow_redirects=False,
            )
        assert response.status_code == 307
        mock_redis.client.setex.assert_awaited_once_with(
            "oauth_login_state:web:fixedstate",
            LOGIN_STATE_TTL,
            _web_login_state_json("/dashboard", nonce="fixedstate"),
        )

    @patch("app.api.v1.endpoints.oauth.redis_cache")
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    async def test_signup_opens_authkit_on_the_sign_up_screen(
        self,
        mock_workos: MagicMock,
        mock_redis: MagicMock,
        client: AsyncClient,
    ):
        """Regression: /signup landed new visitors on AuthKit's Sign in screen, and they backed out."""
        get_url = mock_workos.return_value.user_management.get_authorization_url
        get_url.return_value = "https://workos.example.com/auth"
        mock_redis.client = AsyncMock()
        response = await client.get(
            f"{OAUTH_BASE}/login/workos?screen_hint=sign-up", follow_redirects=False
        )
        assert response.status_code == 307
        assert get_url.call_args.kwargs["screen_hint"] == "sign-up"

    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    async def test_login_rejects_an_unknown_screen_hint(
        self, mock_workos: MagicMock, client: AsyncClient
    ):
        response = await client.get(
            f"{OAUTH_BASE}/login/workos?screen_hint=register", follow_redirects=False
        )
        assert response.status_code == 422
        mock_workos.return_value.user_management.get_authorization_url.assert_not_called()


# ---------------------------------------------------------------------------
# GET /oauth/login/workos/mobile
# ---------------------------------------------------------------------------


class TestLoginWorkOSMobile:
    """GET /api/v1/oauth/login/workos/mobile."""

    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth._store_mobile_redirect", new_callable=AsyncMock)
    async def test_login_mobile_returns_url(
        self,
        mock_store: AsyncMock,
        mock_workos: MagicMock,
        client: AsyncClient,
    ):
        mock_workos.return_value.user_management.get_authorization_url.return_value = (
            "https://workos.example.com/mobile"
        )
        response = await client.get(f"{OAUTH_BASE}/login/workos/mobile")
        assert response.status_code == 200
        data = response.json()
        assert "url" in data
        mock_store.assert_awaited_once()

    @pytest.mark.parametrize(
        ("provider", "workos_provider"),
        [("apple", "AppleOAuth"), ("google", "GoogleOAuth")],
    )
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth._store_mobile_redirect", new_callable=AsyncMock)
    async def test_a_provider_button_opens_that_providers_own_page(
        self,
        mock_store: AsyncMock,
        mock_workos: MagicMock,
        client: AsyncClient,
        provider: str,
        workos_provider: str,
    ):
        authorize = mock_workos.return_value.user_management.get_authorization_url
        authorize.return_value = "https://workos.example.com/provider"

        response = await client.get(f"{OAUTH_BASE}/login/{provider}/mobile")

        assert response.json() == {"url": "https://workos.example.com/provider"}
        assert authorize.call_args.kwargs["provider"] == workos_provider
        assert authorize.call_args.kwargs["state"] == last_await(mock_store).args[0]

    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    async def test_an_unknown_provider_is_refused(
        self, mock_workos: MagicMock, client: AsyncClient
    ):
        response = await client.get(f"{OAUTH_BASE}/login/github/mobile")
        assert response.status_code == 422
        mock_workos.return_value.user_management.get_authorization_url.assert_not_called()


# ---------------------------------------------------------------------------
# GET /oauth/workos/mobile/callback
# ---------------------------------------------------------------------------


class TestWorkOSMobileCallback:
    """GET /api/v1/oauth/workos/mobile/callback."""

    @patch("app.api.v1.endpoints.oauth.store_user_info", new_callable=AsyncMock)
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch(
        "app.api.v1.endpoints.oauth._get_and_delete_mobile_redirect",
        new_callable=AsyncMock,
    )
    async def test_mobile_callback_success(
        self,
        mock_redirect: AsyncMock,
        mock_workos: MagicMock,
        mock_store: AsyncMock,
        client: AsyncClient,
    ):
        mock_redirect.return_value = "gaiamobile://auth/callback"
        mock_workos.return_value.user_management.authenticate_with_code.return_value = (
            _mock_auth_response(picture_url=PICTURE_URL)
        )
        mock_store.return_value = (MagicMock(), False)
        response = await client.get(
            f"{OAUTH_BASE}/workos/mobile/callback?code=abc&state=xyz",
            follow_redirects=False,
        )
        assert response.status_code == 307
        assert "token=" in response.headers["location"]
        mock_store.assert_awaited_once_with(*STORED_PROFILE, auth_method="GoogleOAuth")
        mock_redirect.assert_awaited_once_with("xyz")

    @patch(
        "app.api.v1.endpoints.oauth._get_and_delete_mobile_redirect",
        new_callable=AsyncMock,
    )
    async def test_mobile_callback_no_code(
        self,
        mock_redirect: AsyncMock,
        client: AsyncClient,
    ):
        mock_redirect.return_value = "gaiamobile://auth/callback"
        response = await client.get(
            f"{OAUTH_BASE}/workos/mobile/callback?state=xyz",
            follow_redirects=False,
        )
        assert response.status_code == 307
        assert "error=missing_code" in response.headers["location"]

    @patch("app.api.v1.endpoints.oauth.store_user_info", new_callable=AsyncMock)
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch(
        "app.api.v1.endpoints.oauth._get_and_delete_mobile_redirect",
        new_callable=AsyncMock,
    )
    async def test_mobile_callback_workos_error(
        self,
        mock_redirect: AsyncMock,
        mock_workos: MagicMock,
        mock_store: AsyncMock,
        client: AsyncClient,
    ):
        mock_redirect.return_value = "gaiamobile://auth/callback"
        mock_workos.return_value.user_management.authenticate_with_code.side_effect = Exception(
            "boom"
        )
        response = await client.get(
            f"{OAUTH_BASE}/workos/mobile/callback?code=abc&state=xyz",
            follow_redirects=False,
        )
        assert response.status_code == 307
        assert "error=" in response.headers["location"]

    async def test_mobile_callback_without_state_uses_the_default_deep_link(
        self, client: AsyncClient
    ):
        response = await client.get(f"{OAUTH_BASE}/workos/mobile/callback", follow_redirects=False)
        assert response.headers["location"] == "gaiamobile://auth/callback?error=missing_code"

    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch(
        "app.api.v1.endpoints.oauth._get_and_delete_mobile_redirect",
        new_callable=AsyncMock,
        return_value="gaiamobile://auth/callback",
    )
    async def test_mobile_callback_url_encodes_http_error_details(
        self, mock_redirect: AsyncMock, mock_workos: MagicMock, client: AsyncClient
    ):
        mock_workos.return_value.user_management.authenticate_with_code.side_effect = HTTPException(
            status_code=400, detail="bad /plus+space"
        )
        response = await client.get(
            f"{OAUTH_BASE}/workos/mobile/callback?code=abc&state=xyz",
            follow_redirects=False,
        )
        assert response.headers["location"] == (
            "gaiamobile://auth/callback?error=bad+%2Fplus%2Bspace"
        )


# ---------------------------------------------------------------------------
# GET /oauth/login/workos/desktop
# ---------------------------------------------------------------------------


class TestLoginWorkOSDesktop:
    """GET /api/v1/oauth/login/workos/desktop."""

    @patch("app.api.v1.endpoints.oauth.redis_cache")
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    async def test_login_desktop_goes_straight_to_google(
        self, mock_workos: MagicMock, mock_redis: MagicMock, client: AsyncClient
    ):
        mock_redis.client = AsyncMock()
        authorize = mock_workos.return_value.user_management.get_authorization_url
        authorize.return_value = "https://accounts.google.example"
        response = await client.get(
            f"{OAUTH_BASE}/login/workos/desktop?provider=google&nonce=n1", follow_redirects=False
        )
        assert response.headers["location"] == "https://accounts.google.example"
        assert authorize.call_args.kwargs["provider"] == "GoogleOAuth"
        # The answer still carries the nonce the app checks.
        assert last_await(mock_redis.client.setex).args[2] == "n1"

    @patch("app.api.v1.endpoints.oauth.redis_cache")
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    async def test_login_desktop_redirect(
        self,
        mock_workos: MagicMock,
        mock_redis: MagicMock,
        client: AsyncClient,
    ):
        mock_redis.client = AsyncMock()
        mock_workos.return_value.user_management.get_authorization_url.return_value = (
            "https://workos.example.com/desktop"
        )
        response = await client.get(f"{OAUTH_BASE}/login/workos/desktop", follow_redirects=False)
        assert response.status_code == 307
        assert response.headers["location"] == "https://workos.example.com/desktop"
        kwargs = mock_workos.return_value.user_management.get_authorization_url.call_args.kwargs
        assert kwargs["provider"] == "authkit"
        assert kwargs["redirect_uri"] == settings.WORKOS_DESKTOP_REDIRECT_URI
        assert kwargs["state"]


# ---------------------------------------------------------------------------
# GET /oauth/workos/desktop/callback
# ---------------------------------------------------------------------------


class TestWorkOSDesktopCallback:
    """GET /api/v1/oauth/workos/desktop/callback."""

    @patch("app.api.v1.endpoints.oauth.redis_cache")
    @patch("app.api.v1.endpoints.oauth.store_user_info", new_callable=AsyncMock)
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    async def test_desktop_callback_success(
        self,
        mock_workos: MagicMock,
        mock_store: AsyncMock,
        mock_redis: MagicMock,
        client: AsyncClient,
    ):
        mock_redis.client = AsyncMock()
        mock_redis.client.getdel = AsyncMock(return_value="gaiamobile://auth/callback")
        mock_workos.return_value.user_management.authenticate_with_code.return_value = (
            _mock_auth_response(picture_url=PICTURE_URL)
        )
        mock_store.return_value = (MagicMock(), False)
        response = await client.get(
            f"{OAUTH_BASE}/workos/desktop/callback?code=abc&state=xyz",
            follow_redirects=False,
        )
        assert response.status_code == 307
        assert "gaia://auth/callback?token=" in response.headers["location"]
        mock_store.assert_awaited_once_with(*STORED_PROFILE, auth_method="GoogleOAuth")
        mock_redis.client.getdel.assert_awaited_once_with("oauth_login_state:desktop:xyz")

    async def test_desktop_callback_no_code(self, client: AsyncClient):
        response = await client.get(
            f"{OAUTH_BASE}/workos/desktop/callback",
            follow_redirects=False,
        )
        assert response.status_code == 307
        assert "error=missing_code" in response.headers["location"]

    @patch("app.api.v1.endpoints.oauth.redis_cache")
    @patch("app.api.v1.endpoints.oauth.store_user_info", new_callable=AsyncMock)
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    async def test_desktop_callback_exception(
        self,
        mock_workos: MagicMock,
        mock_store: AsyncMock,
        mock_redis: MagicMock,
        client: AsyncClient,
    ):
        mock_redis.client = AsyncMock()
        mock_redis.client.getdel = AsyncMock(return_value="gaiamobile://auth/callback")
        mock_workos.return_value.user_management.authenticate_with_code.side_effect = Exception(
            "boom"
        )
        response = await client.get(
            f"{OAUTH_BASE}/workos/desktop/callback?code=abc&state=xyz",
            follow_redirects=False,
        )
        assert response.status_code == 307
        assert "error=server_error" in response.headers["location"]


# ---------------------------------------------------------------------------
# GET /oauth/workos/callback
# ---------------------------------------------------------------------------


class TestWorkOSCallback:
    """GET /api/v1/oauth/workos/callback."""

    @patch("app.api.v1.endpoints.oauth.store_user_info", new_callable=AsyncMock)
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_web_callback_success(
        self,
        mock_redis: MagicMock,
        mock_workos: MagicMock,
        mock_store: AsyncMock,
        client: AsyncClient,
    ):
        mock_redis.client.getdel = AsyncMock(return_value=_web_login_state_json(""))
        mock_workos.return_value.user_management.authenticate_with_code.return_value = (
            _mock_auth_response(picture_url=PICTURE_URL)
        )
        mock_store.return_value = (MagicMock(), False)
        response = await client.get(
            f"{OAUTH_BASE}/workos/callback?code=abc&state=xyz",
            headers=_web_nonce_headers(),
            follow_redirects=False,
        )
        assert response.status_code == 307
        assert "wos_session" in response.headers.get("set-cookie", "")
        mock_store.assert_awaited_once_with(
            *STORED_PROFILE, auth_method="GoogleOAuth", external_side_effects=True
        )

    @patch("app.api.v1.endpoints.oauth.log")
    @patch("app.api.v1.endpoints.oauth.store_user_info", new_callable=AsyncMock)
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_an_impersonated_sign_in_is_audited_as_staff_and_not_counted_as_a_login(
        self,
        mock_redis: MagicMock,
        mock_workos: MagicMock,
        mock_store: AsyncMock,
        mock_log: MagicMock,
        client: AsyncClient,
    ):
        mock_redis.client.getdel = AsyncMock(return_value=_web_login_state_json(""))
        auth_response = _mock_auth_response()
        auth_response.impersonator = Impersonator(
            email="staff@heygaia.io", reason="Support ticket 42"
        )
        mock_workos.return_value.user_management.authenticate_with_code.return_value = auth_response
        mock_store.return_value = (USER_ID, False)

        response = await client.get(
            f"{OAUTH_BASE}/workos/callback?code=abc&state=xyz",
            headers=_web_nonce_headers(),
            follow_redirects=False,
        )

        assert response.status_code == 307
        assert last_await(mock_store).kwargs["external_side_effects"] is False
        mock_log.audit.assert_called_once_with(
            "impersonation started",
            actor="staff@heygaia.io",
            target_user_id=USER_ID,
            reason="Support ticket 42",
        )

    @patch("app.api.v1.endpoints.oauth.store_user_info", new_callable=AsyncMock)
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_the_login_cookie_lives_as_long_as_a_refreshed_one(
        self,
        mock_redis: MagicMock,
        mock_workos: MagicMock,
        mock_store: AsyncMock,
        client: AsyncClient,
    ):
        """Regression: sign-in set a browser-session cookie while every refresh set seven days."""
        mock_redis.client.getdel = AsyncMock(return_value=_web_login_state_json(""))
        mock_workos.return_value.user_management.authenticate_with_code.return_value = (
            _mock_auth_response(picture_url=PICTURE_URL)
        )
        mock_store.return_value = (MagicMock(), False)
        response = await client.get(
            f"{OAUTH_BASE}/workos/callback?code=abc&state=xyz",
            headers=_web_nonce_headers(),
            follow_redirects=False,
        )
        assert response.headers.get_list("set-cookie") == session_set_cookies(
            WOS_SESSION_COOKIE, "sealed_token_abc", WOS_SESSION_MAX_AGE_SECONDS, secure=False
        )

    @pytest.mark.regression
    @patch("app.api.v1.endpoints.oauth.store_user_info", new_callable=AsyncMock)
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_web_callback_hands_on_the_method_workos_reports(
        self,
        mock_redis: MagicMock,
        mock_workos: MagicMock,
        mock_store: AsyncMock,
        client: AsyncClient,
    ):
        mock_redis.client.getdel = AsyncMock(return_value=_web_login_state_json(""))
        mock_workos.return_value.user_management.authenticate_with_code.return_value = (
            _mock_auth_response()
        )
        mock_store.return_value = (MagicMock(), False)

        await client.get(
            f"{OAUTH_BASE}/workos/callback?code=abc&state=xyz",
            headers=_web_nonce_headers(),
            follow_redirects=False,
        )

        assert last_await(mock_store).kwargs["auth_method"] == "GoogleOAuth"

    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_web_callback_no_code(self, mock_redis: MagicMock, client: AsyncClient):
        mock_redis.client.getdel = AsyncMock(return_value="gaiamobile://auth/callback")
        response = await client.get(
            f"{OAUTH_BASE}/workos/callback?state=xyz",
            follow_redirects=False,
        )
        assert response.status_code == 307
        assert "error=missing_code" in response.headers["location"]

    @patch("app.api.v1.endpoints.oauth.store_user_info", new_callable=AsyncMock)
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_web_callback_with_return_url(
        self,
        mock_redis: MagicMock,
        mock_workos: MagicMock,
        mock_store: AsyncMock,
        client: AsyncClient,
    ):
        mock_redis.client.getdel = AsyncMock(return_value=_web_login_state_json("/settings"))
        mock_workos.return_value.user_management.authenticate_with_code.return_value = (
            _mock_auth_response()
        )
        mock_store.return_value = (MagicMock(), False)
        response = await client.get(
            f"{OAUTH_BASE}/workos/callback?code=abc&state=xyz",
            headers=_web_nonce_headers(),
            follow_redirects=False,
        )
        assert response.status_code == 307
        assert "/settings" in response.headers["location"]
        mock_redis.client.getdel.assert_awaited_once_with("oauth_login_state:web:xyz")

    @patch("app.api.v1.endpoints.oauth.store_user_info", new_callable=AsyncMock)
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_web_callback_never_follows_an_unsafe_stored_return_url(
        self,
        mock_redis: MagicMock,
        mock_workos: MagicMock,
        mock_store: AsyncMock,
        client: AsyncClient,
    ):
        mock_redis.client.getdel = AsyncMock(return_value=_web_login_state_json("//evil.example"))
        mock_workos.return_value.user_management.authenticate_with_code.return_value = (
            _mock_auth_response()
        )
        mock_store.return_value = (MagicMock(), False)

        response = await client.get(
            f"{OAUTH_BASE}/workos/callback?code=abc&state=xyz",
            headers=_web_nonce_headers(),
            follow_redirects=False,
        )

        assert response.headers["location"] == f"{FRONTEND}/redirect"

    @patch("app.api.v1.endpoints.oauth.store_user_info", new_callable=AsyncMock)
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_web_callback_exception(
        self,
        mock_redis: MagicMock,
        mock_workos: MagicMock,
        mock_store: AsyncMock,
        client: AsyncClient,
    ):
        mock_redis.client.getdel = AsyncMock(return_value=_web_login_state_json(""))
        mock_workos.return_value.user_management.authenticate_with_code.side_effect = Exception(
            "boom"
        )
        response = await client.get(
            f"{OAUTH_BASE}/workos/callback?code=abc&state=xyz",
            headers=_web_nonce_headers(),
            follow_redirects=False,
        )
        assert response.status_code == 307
        assert "error=server_error" in response.headers["location"]


# ---------------------------------------------------------------------------
# GET /oauth/composio/callback
# ---------------------------------------------------------------------------


def _composio_state(
    redirect_path: str = "/integrations", connected_account_id: str = ""
) -> OAuthStateData:
    return {
        "redirect_path": redirect_path,
        "user_id": USER_ID,
        "integration_id": "gmail",
        "connected_account_id": connected_account_id,
        "started_from": "web",
        "browser_proof": "",
        "replaces_account_id": "",
    }


class TestComposioCallback:
    """GET /api/v1/oauth/composio/callback."""

    @pytest.fixture
    def composio_state(self):
        with patch(
            "app.api.v1.endpoints.oauth.validate_and_consume_oauth_state",
            new_callable=AsyncMock,
            return_value=_composio_state(),
        ) as mock_state:
            yield mock_state

    @pytest.fixture
    def completed_connection(self):
        with patch(
            "app.services.oauth.connect_finish.complete_composio_connection",
            new_callable=AsyncMock,
        ) as mock_complete:
            yield mock_complete

    @pytest.fixture
    def route_log(self):
        with patch("app.api.v1.endpoints.oauth.log") as mock_log:
            yield mock_log

    @patch("app.services.oauth.composio_callback.capture")
    @patch(
        "app.services.oauth.composio_callback.handle_oauth_connection",
        new_callable=AsyncMock,
        return_value=NEW_ACCOUNT,
    )
    @patch(
        "app.services.oauth.composio_callback.integration_for_auth_config", new_callable=AsyncMock
    )
    @patch("app.services.oauth.composio_callback.get_composio_service")
    @patch(
        "app.api.v1.endpoints.oauth.validate_and_consume_oauth_state",
        new_callable=AsyncMock,
    )
    async def test_composio_callback_success(
        self,
        mock_state: AsyncMock,
        mock_composio: MagicMock,
        mock_config: MagicMock,
        mock_handle: AsyncMock,
        mock_capture: MagicMock,
        client: AsyncClient,
    ):
        mock_state.return_value = _composio_state()
        account = MagicMock()
        account.auth_config.id = "config1"
        account.user_id = USER_ID
        mock_composio.return_value.get_connected_account_by_id.return_value = account
        integration = MagicMock()
        integration.id = "gmail"
        integration.provider = "google"
        mock_config.return_value = integration
        response = await client.get(
            f"{OAUTH_BASE}/composio/callback?status=success&state=tok&connectedAccountId=acc1",
            follow_redirects=False,
        )
        assert response.status_code == 307
        assert "oauth_success=true" in response.headers["location"]
        mock_state.assert_awaited_once_with("tok")
        # Explicit user id, not the request context: Composio redirects the
        # browser here with no WorkOS session, so a context capture would land
        # the connection on an anonymous profile.
        mock_capture.assert_called_once_with(
            UserId(USER_ID),
            IntegrationConnected(integration_id="gmail", provider="google", is_reconnect=False),
        )

    @pytest.mark.usefixtures("stubbed_oauth_side_effects")
    @patch(
        "app.services.oauth.composio_callback.integration_for_auth_config", new_callable=AsyncMock
    )
    @patch("app.services.oauth.composio_callback.get_composio_service")
    @patch(
        "app.api.v1.endpoints.oauth.validate_and_consume_oauth_state",
        new_callable=AsyncMock,
    )
    async def test_a_callback_without_the_account_id_uses_the_one_minted_at_initiate(
        self,
        mock_state: AsyncMock,
        mock_composio: MagicMock,
        mock_config: MagicMock,
        client: AsyncClient,
    ):
        """Composio's hosted Connect Link redirects back without connectedAccountId; the OAuth state recorded it at initiate."""
        mock_state.return_value = _composio_state(connected_account_id="acc_from_initiate")
        account = MagicMock()
        account.auth_config.id = "config1"
        account.user_id = USER_ID
        mock_composio.return_value.get_connected_account_by_id.return_value = account
        integration = MagicMock()
        integration.id = "gmail"
        integration.provider = "google"
        mock_config.return_value = integration

        response = await client.get(
            f"{OAUTH_BASE}/composio/callback?status=success&state=tok",
            follow_redirects=False,
        )

        assert response.status_code == 307
        assert "oauth_success=true" in response.headers["location"]
        mock_composio.return_value.get_connected_account_by_id.assert_called_once_with(
            "acc_from_initiate"
        )

    @pytest.mark.usefixtures("composio_state")
    async def test_no_account_id_anywhere_still_fails_the_connection(
        self, completed_connection: AsyncMock, client: AsyncClient
    ):
        """With nothing on the state and nothing in the callback there is no account to resolve; that must fail rather than proceed on an empty id."""
        response = await client.get(
            f"{OAUTH_BASE}/composio/callback?status=success&state=tok",
            follow_redirects=False,
        )

        assert response.status_code == 307
        assert response.headers["location"] == f"{FRONTEND}/integrations?oauth_error=failed"
        completed_connection.assert_not_awaited()

    @pytest.mark.usefixtures("composio_state")
    async def test_a_connect_over_the_account_limit_says_so(
        self, completed_connection: AsyncMock, client: AsyncClient
    ):
        completed_connection.return_value = ConnectionRejected(reason="account_limit")

        response = await client.get(
            f"{OAUTH_BASE}/composio/callback?status=success&state=tok&connectedAccountId=acc1",
            follow_redirects=False,
        )

        assert response.headers["location"] == (
            f"{FRONTEND}/integrations?oauth_error=account_limit"
        )

    @patch(
        "app.api.v1.endpoints.oauth.validate_and_consume_oauth_state",
        new_callable=AsyncMock,
    )
    async def test_composio_callback_invalid_state(
        self, mock_state: AsyncMock, client: AsyncClient
    ):
        mock_state.return_value = None
        response = await client.get(
            f"{OAUTH_BASE}/composio/callback?status=success&state=bad",
            follow_redirects=False,
        )
        assert response.status_code == 307
        assert response.headers["location"] == f"{FRONTEND}/redirect?oauth_error=invalid_state"

    @pytest.mark.usefixtures("composio_state")
    async def test_composio_callback_failed_status(self, route_log: MagicMock, client: AsyncClient):
        response = await client.get(
            f"{OAUTH_BASE}/composio/callback?status=failed&state=tok",
            follow_redirects=False,
        )
        assert response.status_code == 307
        assert response.headers["location"] == f"{FRONTEND}/integrations?oauth_error=failed"
        route_log.set.assert_called_once_with(
            operation="composio_callback", oauth={"provider": "composio", "status": "failed"}
        )

    @pytest.mark.usefixtures("composio_state")
    async def test_composio_callback_access_denied(self, client: AsyncClient):
        cancelled = _callbacks("integration", "cancelled")
        failed = _callbacks("integration", "failed")
        response = await client.get(
            f"{OAUTH_BASE}/composio/callback?status=failed&state=tok&error=access_denied",
            follow_redirects=False,
        )
        assert response.status_code == 307
        assert response.headers["location"] == f"{FRONTEND}/integrations?oauth_error=cancelled"
        # The user said no on the consent screen: counted, but not a failure.
        assert _callbacks("integration", "cancelled") == cancelled + 1
        assert _callbacks("integration", "failed") == failed

    @patch(
        "app.api.v1.endpoints.oauth.validate_and_consume_oauth_state",
        new_callable=AsyncMock,
    )
    async def test_a_missing_account_id_lands_on_the_state_redirect_path(
        self,
        mock_state: AsyncMock,
        completed_connection: AsyncMock,
        client: AsyncClient,
    ):
        mock_state.return_value = _composio_state(redirect_path="/settings")

        response = await client.get(
            f"{OAUTH_BASE}/composio/callback?status=success&state=tok",
            follow_redirects=False,
        )

        assert response.status_code == 307
        assert response.headers["location"] == f"{FRONTEND}/settings?oauth_error=failed"
        completed_connection.assert_not_awaited()

    @pytest.mark.parametrize(
        ("query", "completion", "ending"),
        [
            (
                "status=success&connectedAccountId=acc1",
                ConnectionCompleted(
                    user_id=USER_ID,
                    integration_id="gmail",
                    provider="google",
                    outcome=AccountConnectOutcome.ADDED,
                ),
                "oauth_success=true&integration=gmail&account_outcome=added",
            ),
            ("status=failed&error=access_denied", None, "oauth_error=cancelled"),
            ("status=failed", None, "oauth_error=failed"),
            (
                "status=success&connectedAccountId=acc1",
                ConnectionRejected(reason="account_limit"),
                "oauth_error=account_limit",
            ),
            (
                "status=success&connectedAccountId=acc1",
                ConnectionRejected(reason="account_not_found"),
                "oauth_error=failed",
            ),
            (
                "status=success&connectedAccountId=acc1",
                RuntimeError("composio is down"),
                "oauth_error=failed",
            ),
        ],
    )
    async def test_a_connect_started_on_the_phone_always_ends_back_in_the_app(
        self,
        composio_state: AsyncMock,
        completed_connection: AsyncMock,
        client: AsyncClient,
        query: str,
        completion: ConnectionCompleted | ConnectionRejected | RuntimeError | None,
        ending: str,
    ):
        composio_state.return_value = {
            **composio_state.return_value,
            "redirect_path": MOBILE_CONNECT_RETURN_PATH,
        }
        completed_connection.side_effect = [completion]

        response = await client.get(
            f"{OAUTH_BASE}/composio/callback?state=tok&{query}", follow_redirects=False
        )

        assert response.headers["location"] == f"gaiamobile://integrations/connected?{ending}"

    async def test_the_callback_consumes_the_state_token_it_was_given(
        self, composio_state: AsyncMock, completed_connection: AsyncMock, client: AsyncClient
    ):
        completed_connection.return_value = ConnectionCompleted(
            user_id="uid1",
            integration_id="gmail",
            provider="google",
            outcome=AccountConnectOutcome.ADDED,
        )

        await client.get(
            f"{OAUTH_BASE}/composio/callback?status=success&state=tok_abc&connectedAccountId=acc1",
            follow_redirects=False,
        )

        composio_state.assert_awaited_once_with("tok_abc")

    @pytest.mark.usefixtures("composio_state")
    async def test_the_callback_id_is_handed_to_the_service_with_the_state_user(
        self, completed_connection: AsyncMock, route_log: MagicMock, client: AsyncClient
    ):
        completed_connection.return_value = ConnectionCompleted(
            user_id=USER_ID,
            integration_id="gmail",
            provider="google",
            outcome=AccountConnectOutcome.ADDED,
        )

        response = await client.get(
            f"{OAUTH_BASE}/composio/callback?status=success&state=tok&connectedAccountId=acc1",
            follow_redirects=False,
        )

        assert response.status_code == 307
        assert (
            response.headers["location"]
            == f"{FRONTEND}/integrations?oauth_success=true&integration=gmail&account_outcome=added"
        )
        assert last_await(completed_connection).args == ("acc1",)
        assert last_await(completed_connection).kwargs["expected_user_id"] == USER_ID
        assert isinstance(
            last_await(completed_connection).kwargs["background_tasks"], BackgroundTasks
        )
        route_log.set.assert_called_once_with(
            operation="composio_callback", oauth={"provider": "composio", "status": "success"}
        )
        route_log.audit.assert_called_once_with(
            "integration connected", actor=USER_ID, resource="gmail", provider="google"
        )

    async def test_a_redirect_path_with_a_query_appends_the_success_flag(
        self, completed_connection: AsyncMock, route_log: MagicMock, client: AsyncClient
    ):
        completed_connection.return_value = ConnectionCompleted(
            user_id=USER_ID,
            integration_id="gmail",
            provider="google",
            outcome=AccountConnectOutcome.ADDED,
        )
        with patch(
            "app.api.v1.endpoints.oauth.validate_and_consume_oauth_state",
            new_callable=AsyncMock,
            return_value=_composio_state(redirect_path="/integrations?tab=all"),
        ):
            response = await client.get(
                f"{OAUTH_BASE}/composio/callback?status=success&state=tok&connectedAccountId=acc1",
                follow_redirects=False,
            )

        assert response.status_code == 307
        assert (
            response.headers["location"]
            == f"{FRONTEND}/integrations?tab=all&oauth_success=true&integration=gmail"
            "&account_outcome=added"
        )

    @pytest.mark.parametrize(
        ("reason", "location"),
        [
            ("account_not_found", f"{FRONTEND}/redirect?oauth_error=failed"),
            ("user_missing", f"{FRONTEND}/redirect?oauth_error=failed"),
            ("config_missing", f"{FRONTEND}/integrations?oauth_error=failed"),
            ("user_mismatch", f"{FRONTEND}/integrations?oauth_error=user_mismatch"),
        ],
    )
    @pytest.mark.usefixtures("composio_state")
    async def test_a_rejected_connection_redirects_by_reason(
        self,
        reason: RejectionReason,
        location: str,
        completed_connection: AsyncMock,
        route_log: MagicMock,
        client: AsyncClient,
    ):
        """Send an unresolvable account to the generic page, and a known integration's mismatch back home."""
        completed_connection.return_value = ConnectionRejected(reason=reason)

        response = await client.get(
            f"{OAUTH_BASE}/composio/callback?status=success&state=tok&connectedAccountId=acc1",
            follow_redirects=False,
        )

        assert response.status_code == 307
        assert response.headers["location"] == location
        route_log.audit.assert_not_called()

    @pytest.mark.usefixtures("composio_state")
    async def test_a_service_crash_is_logged_and_lands_on_the_generic_page(
        self, completed_connection: AsyncMock, route_log: MagicMock, client: AsyncClient
    ):
        completed_connection.side_effect = RuntimeError("composio down")

        response = await client.get(
            f"{OAUTH_BASE}/composio/callback?status=success&state=tok&connectedAccountId=acc1",
            follow_redirects=False,
        )

        assert response.status_code == 307
        assert response.headers["location"] == f"{FRONTEND}/redirect?oauth_error=failed"
        route_log.error.assert_called_once_with(
            f"{LogTag.OAUTH} Unexpected error in Composio callback",
            connected_account_id="acc1",
            error_type="RuntimeError",
            error="composio down",
            exc_info=True,
        )
        route_log.audit.assert_not_called()

    @pytest.mark.usefixtures("composio_state")
    async def test_a_connection_that_lands_counts_ok_and_one_that_is_rejected_counts_failed(
        self, completed_connection: AsyncMock, client: AsyncClient
    ):
        completed_connection.return_value = ConnectionCompleted(
            user_id=USER_ID,
            integration_id="gmail",
            provider="google",
            outcome=AccountConnectOutcome.ADDED,
        )
        url = f"{OAUTH_BASE}/composio/callback?status=success&state=tok&connectedAccountId=acc1"
        ok = _callbacks("integration", "ok")
        failed = _callbacks("integration", "failed")

        await client.get(url, follow_redirects=False)
        assert (_callbacks("integration", "ok"), _callbacks("integration", "failed")) == (
            ok + 1,
            failed,
        )

        completed_connection.return_value = ConnectionRejected(reason="user_mismatch")
        await client.get(url, follow_redirects=False)
        assert _callbacks("integration", "failed") == failed + 1
        assert _callbacks("integration", "ok") == ok + 1


LOGIN_CALLBACKS = ("workos/desktop/callback", "workos/mobile/callback", "workos/callback")


class TestOAuthCallbackMetric:
    @pytest.mark.parametrize("path", LOGIN_CALLBACKS)
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_a_login_callback_without_a_code_counts_failed(
        self, mock_redis: MagicMock, path: str, client: AsyncClient
    ):
        mock_redis.client.getdel = AsyncMock(return_value="gaiamobile://auth/callback")
        before = _callbacks("login", "failed")

        response = await client.get(f"{OAUTH_BASE}/{path}", follow_redirects=False)

        assert "error=missing_code" in response.headers["location"]
        assert _callbacks("login", "failed") == before + 1

    @pytest.mark.parametrize("path", LOGIN_CALLBACKS)
    @patch("app.api.v1.endpoints.oauth.store_user_info", new_callable=AsyncMock)
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_a_login_that_signs_in_counts_ok(
        self,
        mock_redis: MagicMock,
        mock_workos: MagicMock,
        mock_store: AsyncMock,
        path: str,
        client: AsyncClient,
    ):
        mock_redis.client.getdel = AsyncMock(
            return_value=(
                _web_login_state_json("")
                if path == "workos/callback"
                else "gaiamobile://auth/callback"
            )
        )
        mock_workos.return_value.user_management.authenticate_with_code.return_value = (
            _mock_auth_response(picture_url=PICTURE_URL)
        )
        mock_store.return_value = (MagicMock(), False)
        before = (_callbacks("login", "ok"), _callbacks("login", "failed"))

        response = await client.get(
            f"{OAUTH_BASE}/{path}?code=abc&state=xyz",
            headers=_web_nonce_headers() if path == "workos/callback" else None,
            follow_redirects=False,
        )

        assert "error=" not in response.headers["location"]
        assert (_callbacks("login", "ok"), _callbacks("login", "failed")) == (
            before[0] + 1,
            before[1],
        )

    @pytest.mark.parametrize("path", LOGIN_CALLBACKS)
    @patch("app.api.v1.endpoints.oauth.store_user_info", new_callable=AsyncMock)
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_a_login_refused_with_an_http_error_counts_failed(
        self,
        mock_redis: MagicMock,
        mock_workos: MagicMock,
        mock_store: AsyncMock,
        path: str,
        client: AsyncClient,
    ):
        mock_redis.client.getdel = AsyncMock(
            return_value=(
                _web_login_state_json("")
                if path == "workos/callback"
                else "gaiamobile://auth/callback"
            )
        )
        mock_workos.return_value.user_management.authenticate_with_code.return_value = (
            _mock_auth_response(picture_url=PICTURE_URL)
        )
        mock_store.side_effect = HTTPException(status_code=403, detail="signups_closed")
        before = (_callbacks("login", "ok"), _callbacks("login", "failed"))

        response = await client.get(
            f"{OAUTH_BASE}/{path}?code=abc&state=xyz",
            headers=_web_nonce_headers() if path == "workos/callback" else None,
            follow_redirects=False,
        )

        assert response.headers["location"].endswith("?error=signups_closed")
        assert (_callbacks("login", "ok"), _callbacks("login", "failed")) == (
            before[0],
            before[1] + 1,
        )

    @pytest.mark.parametrize("path", LOGIN_CALLBACKS)
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_a_login_that_raises_counts_failed(
        self, mock_redis: MagicMock, mock_workos: MagicMock, path: str, client: AsyncClient
    ):
        mock_redis.client.getdel = AsyncMock(
            return_value=(
                _web_login_state_json("")
                if path == "workos/callback"
                else "gaiamobile://auth/callback"
            )
        )
        mock_workos.return_value.user_management.authenticate_with_code.side_effect = Exception(
            "boom"
        )
        before = (_callbacks("login", "ok"), _callbacks("login", "failed"))

        response = await client.get(
            f"{OAUTH_BASE}/{path}?code=abc&state=xyz",
            headers=_web_nonce_headers() if path == "workos/callback" else None,
            follow_redirects=False,
        )

        assert response.headers["location"].endswith("?error=server_error")
        assert (_callbacks("login", "ok"), _callbacks("login", "failed")) == (
            before[0],
            before[1] + 1,
        )

    def test_every_callback_series_exists_before_its_first_callback(self):
        OAUTH_CALLBACK_TOTAL.clear()

        create_oauth_callback_series()

        assert series_labels("gaia_oauth_callback_total") == {
            (flow, outcome)
            for flow in ("login", "integration")
            for outcome in ("ok", "failed", "cancelled")
        }


class TestOAuthLoginSecurity:
    """Regression guards for login CSRF and mobile redirect-token exfiltration."""

    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    async def test_mobile_login_rejects_an_external_redirect_uri(
        self, mock_workos: MagicMock, client: AsyncClient
    ):
        response = await client.get(
            f"{OAUTH_BASE}/login/workos/mobile",
            params={"redirect_uri": "https://attacker.example/cb"},
            follow_redirects=False,
        )
        assert response.status_code == 400
        mock_workos.assert_not_called()

    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_web_callback_rejects_unknown_state_before_exchanging_code(
        self, mock_redis: MagicMock, mock_workos: MagicMock, client: AsyncClient
    ):
        mock_redis.client = AsyncMock()
        mock_redis.client.getdel = AsyncMock(return_value=None)
        response = await client.get(
            f"{OAUTH_BASE}/workos/callback?code=abc&state=unknown",
            follow_redirects=False,
        )
        assert "error=invalid_state" in response.headers["location"]
        mock_workos.return_value.user_management.authenticate_with_code.assert_not_called()

    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_desktop_callback_rejects_unknown_state_before_exchanging_code(
        self, mock_redis: MagicMock, mock_workos: MagicMock, client: AsyncClient
    ):
        mock_redis.client = AsyncMock()
        mock_redis.client.getdel = AsyncMock(return_value=None)
        response = await client.get(
            f"{OAUTH_BASE}/workos/desktop/callback?code=abc&state=unknown",
            follow_redirects=False,
        )
        assert "error=invalid_state" in response.headers["location"]
        mock_workos.return_value.user_management.authenticate_with_code.assert_not_called()

    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_mobile_callback_rejects_unknown_state_before_exchanging_code(
        self, mock_redis: MagicMock, mock_workos: MagicMock, client: AsyncClient
    ):
        mock_redis.client = AsyncMock()
        mock_redis.client.getdel = AsyncMock(return_value=None)
        response = await client.get(
            f"{OAUTH_BASE}/workos/mobile/callback?code=abc&state=unknown",
            follow_redirects=False,
        )
        assert "error=invalid_state" in response.headers["location"]
        mock_workos.return_value.user_management.authenticate_with_code.assert_not_called()


class _LoginRedis:
    """The two Redis commands a login state uses, holding what was stored."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def setex(self, key: str, _ttl: int, value: str) -> None:
        self.values[key] = value

    async def getdel(self, key: str) -> str | None:
        return self.values.pop(key, None)


class TestWebLoginBrowserBinding:
    """A web sign-in completes only in the browser that started it."""

    @pytest.fixture(autouse=True)
    def workos(self) -> Iterator[MagicMock]:
        with (
            patch("app.api.v1.endpoints.oauth.redis_cache") as redis,
            patch("app.api.v1.endpoints.oauth.get_workos_client") as get_client,
            patch(
                "app.api.v1.endpoints.oauth.store_user_info",
                AsyncMock(return_value=(USER_ID, False)),
            ),
        ):
            redis.client = _LoginRedis()
            management = get_client.return_value.user_management
            management.get_authorization_url.return_value = "https://workos.example.com/auth"
            management.authenticate_with_code.return_value = _mock_auth_response()
            yield management

    async def _start(self, client: AsyncClient, workos: MagicMock, return_url: str = "/c") -> str:
        """Open a sign-in in this browser and return its state."""
        await client.get(
            f"{OAUTH_BASE}/login/workos", params={"return_url": return_url}, follow_redirects=False
        )
        return workos.get_authorization_url.call_args.kwargs["state"]

    async def _come_back(self, client: AsyncClient, state: str) -> str:
        response = await client.get(
            f"{OAUTH_BASE}/workos/callback?code=abc&state={state}", follow_redirects=False
        )
        return response.headers["location"]

    async def test_the_browser_that_started_a_sign_in_finishes_it(
        self, client: AsyncClient, workos: MagicMock
    ) -> None:
        state = await self._start(client, workos, "/dashboard")

        assert await self._come_back(client, state) == f"{FRONTEND}/dashboard"

    @pytest.mark.regression
    async def test_a_browser_that_did_not_start_the_sign_in_is_refused_before_the_code_is_spent(
        self, client: AsyncClient, workos: MagicMock
    ) -> None:
        state = await self._start(client, workos)
        client.cookies.clear()

        assert await self._come_back(client, state) == f"{FRONTEND}/login?error=invalid_state"
        workos.authenticate_with_code.assert_not_called()

    async def test_a_guessed_cookie_is_refused(
        self, client: AsyncClient, workos: MagicMock
    ) -> None:
        state = await self._start(client, workos)
        client.cookies.clear()
        client.cookies.set(f"{auth.LOGIN_BROWSER_COOKIE}_{state}", "guessed")

        assert await self._come_back(client, state) == f"{FRONTEND}/login?error=invalid_state"
        workos.authenticate_with_code.assert_not_called()

    async def test_sign_ins_open_in_two_tabs_both_finish(
        self, client: AsyncClient, workos: MagicMock
    ) -> None:
        first = await self._start(client, workos, "/first")
        second = await self._start(client, workos, "/second")

        assert await self._come_back(client, first) == f"{FRONTEND}/first"
        assert await self._come_back(client, second) == f"{FRONTEND}/second"

    @pytest.mark.parametrize("scheme", ["http", "https"])
    async def test_the_cookie_is_httponly_short_lived_and_kept_to_the_oauth_routes(
        self, client: AsyncClient, workos: MagicMock, scheme: str
    ) -> None:
        with patch("app.api.v1.endpoints.oauth.secrets.token_urlsafe", return_value="fixed"):
            response = await client.get(
                f"{OAUTH_BASE}/login/workos",
                headers={"x-forwarded-proto": scheme},
                follow_redirects=False,
            )

        secure = "; Secure" if scheme == "https" else ""
        assert response.headers.get_list("set-cookie") == [
            f"{auth.LOGIN_BROWSER_COOKIE}_fixed=fixed; HttpOnly; Max-Age={LOGIN_STATE_TTL}; "
            f"Path=/api/v1/oauth; SameSite=lax{secure}"
        ]


class TestOAuthStateHelpers:
    """Direct coverage for the state/redirect helpers that guard login callbacks."""

    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_store_login_state_uses_the_flow_and_state_key(self, mock_redis: MagicMock):
        mock_redis.client = AsyncMock()

        await _store_login_state("web", "state1", "/dashboard")

        mock_redis.client.setex.assert_awaited_once_with(
            "oauth_login_state:web:state1", LOGIN_STATE_TTL, "/dashboard"
        )

    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_store_login_state_defaults_to_an_empty_return_url(self, mock_redis: MagicMock):
        mock_redis.client = AsyncMock()

        await _store_login_state("desktop", "state1")

        mock_redis.client.setex.assert_awaited_once_with(
            "oauth_login_state:desktop:state1", LOGIN_STATE_TTL, ""
        )

    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_consume_login_state_returns_the_stored_value_once(self, mock_redis: MagicMock):
        mock_redis.client = AsyncMock()
        mock_redis.client.getdel = AsyncMock(return_value="")

        assert await _consume_login_state("web", "state1") == ""
        mock_redis.client.getdel.assert_awaited_once_with("oauth_login_state:web:state1")

    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_consume_login_state_without_state_does_not_hit_redis(
        self, mock_redis: MagicMock
    ):
        mock_redis.client = AsyncMock()

        assert await _consume_login_state("web", None) is None
        mock_redis.client.getdel.assert_not_awaited()

    @pytest.mark.parametrize(
        "redirect_uri",
        [
            "",
            None,
            "gaiamobile://auth/callback",
        ],
    )
    def test_accepts_only_the_mobile_deep_link(self, redirect_uri: str | None) -> None:
        assert _validate_mobile_redirect(redirect_uri) == MOBILE_DEEP_LINK

    @pytest.mark.parametrize(
        "redirect_uri",
        [
            "https://attacker.example/cb",
            "gaiamobile://evil/callback",
            "gaiamobile://auth/other",
            "gaiamobile://auth/callback?x=1",
            "gaiamobile://auth/callback#frag",
            "gaiamobile://user:pass@auth/callback",
            "gaiamobile://user@auth/callback",
            "gaiamobile://:pass@auth/callback",
        ],
    )
    def test_rejects_every_other_mobile_redirect_shape(self, redirect_uri: str) -> None:
        with pytest.raises(HTTPException) as exc_info:
            _validate_mobile_redirect(redirect_uri)

        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == "Invalid redirect_uri"

    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_mobile_redirect_is_consumed_atomically(self, mock_redis: MagicMock):
        mock_redis.client = AsyncMock()
        mock_redis.client.getdel = AsyncMock(return_value="gaiamobile://auth/callback")

        assert await _get_and_delete_mobile_redirect("state1") == "gaiamobile://auth/callback"
        mock_redis.client.getdel.assert_awaited_once_with("mobile_redirect:state1")

    @patch("app.api.v1.endpoints.oauth.redis_cache")
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    async def test_web_login_stores_an_empty_return_url(
        self, mock_workos: MagicMock, mock_redis: MagicMock, client: AsyncClient
    ):
        mock_redis.client = AsyncMock()
        mock_workos.return_value.user_management.get_authorization_url.return_value = (
            "https://workos.example.com/auth"
        )
        with patch(
            "app.api.v1.endpoints.oauth.secrets.token_urlsafe", return_value="fixedstate"
        ) as token:
            response = await client.get(f"{OAUTH_BASE}/login/workos", follow_redirects=False)

        assert response.status_code == 307
        assert token.call_args_list == [call(32), call(32)]
        mock_redis.client.setex.assert_awaited_once()
        assert mock_redis.client.setex.await_args.args[0] == "oauth_login_state:web:fixedstate"
        assert mock_redis.client.setex.await_args.args[2] == _web_login_state_json(
            "", nonce="fixedstate"
        )

    @pytest.mark.parametrize(
        ("query", "workos_provider"), [("", "authkit"), ("?provider=google", "GoogleOAuth")]
    )
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    async def test_web_login_opens_the_page_it_was_asked_for(
        self,
        mock_workos: MagicMock,
        mock_redis: MagicMock,
        client: AsyncClient,
        query: str,
        workos_provider: str,
    ):
        mock_redis.client = AsyncMock()
        authorize = mock_workos.return_value.user_management.get_authorization_url
        authorize.return_value = "https://workos.example.com/auth"
        response = await client.get(f"{OAUTH_BASE}/login/workos{query}", follow_redirects=False)
        assert response.status_code == 307
        assert authorize.call_args.kwargs["provider"] == workos_provider

    async def test_web_login_rejects_an_unsafe_return_url(self, client: AsyncClient):
        response = await client.get(
            f"{OAUTH_BASE}/login/workos?return_url=https://evil.example",
            follow_redirects=False,
        )
        assert response.status_code == 400
        assert response.json()["message"] == "Invalid return_url"

    @patch("app.api.v1.endpoints.oauth.redis_cache")
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    async def test_desktop_login_stores_its_own_state_and_uses_32_random_bytes(
        self, mock_workos: MagicMock, mock_redis: MagicMock, client: AsyncClient
    ):
        mock_redis.client = AsyncMock()
        mock_workos.return_value.user_management.get_authorization_url.return_value = (
            "https://workos.example.com/desktop"
        )
        with patch(
            "app.api.v1.endpoints.oauth.secrets.token_urlsafe", return_value="fixedstate"
        ) as token:
            await client.get(f"{OAUTH_BASE}/login/workos/desktop", follow_redirects=False)

        token.assert_called_once_with(32)
        mock_redis.client.setex.assert_awaited_once()
        assert mock_redis.client.setex.await_args.args == (
            "oauth_login_state:desktop:fixedstate",
            LOGIN_STATE_TTL,
            "",
        )
        assert (
            mock_workos.return_value.user_management.get_authorization_url.call_args.kwargs["state"]
            == "fixedstate"
        )

    @patch("app.api.v1.endpoints.oauth.observe_oauth_callback")
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_invalid_state_callbacks_observe_failed_login(
        self,
        mock_redis: MagicMock,
        mock_workos: MagicMock,
        mock_observe: MagicMock,
        client: AsyncClient,
    ):
        mock_redis.client = AsyncMock()
        mock_redis.client.getdel = AsyncMock(return_value=None)
        for path in ("workos/callback", "workos/desktop/callback", "workos/mobile/callback"):
            response = await client.get(
                f"{OAUTH_BASE}/{path}?code=abc&state=unknown", follow_redirects=False
            )
            assert "error=invalid_state" in response.headers["location"]
        assert (
            mock_observe.call_args_list == [call(OAuthFlow.LOGIN, OAuthCallbackOutcome.FAILED)] * 3
        )
        mock_workos.return_value.user_management.authenticate_with_code.assert_not_called()

    @patch("app.api.v1.endpoints.oauth.observe_oauth_callback")
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_web_callback_defaults_to_redirect_when_no_return_url_is_stored(
        self,
        mock_redis: MagicMock,
        mock_workos: MagicMock,
        mock_observe: MagicMock,
        client: AsyncClient,
    ):
        mock_redis.client = AsyncMock()
        mock_redis.client.getdel = AsyncMock(return_value=_web_login_state_json(""))
        mock_workos.return_value.user_management.authenticate_with_code.return_value = (
            _mock_auth_response()
        )
        with patch("app.api.v1.endpoints.oauth.store_user_info", new_callable=AsyncMock) as store:
            store.return_value = (USER_ID, False)
            response = await client.get(
                f"{OAUTH_BASE}/workos/callback?code=abc&state=xyz",
                headers=_web_nonce_headers(),
                follow_redirects=False,
            )
        assert response.headers["location"] == f"{settings.FRONTEND_URL}/redirect"

    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    @patch(
        "app.api.v1.endpoints.oauth._get_and_delete_mobile_redirect",
        new_callable=AsyncMock,
        return_value="https://attacker.example/cb",
    )
    async def test_mobile_callback_rejects_an_unsafe_stored_redirect_without_exchanging(
        self,
        mock_redirect: AsyncMock,
        mock_redis: MagicMock,
        mock_workos: MagicMock,
        client: AsyncClient,
    ):
        response = await client.get(
            f"{OAUTH_BASE}/workos/mobile/callback?code=abc&state=xyz",
            follow_redirects=False,
        )
        assert "error=invalid_state" in response.headers["location"]
        mock_workos.return_value.user_management.authenticate_with_code.assert_not_called()

    @patch("app.api.v1.endpoints.oauth.store_user_info", new_callable=AsyncMock)
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    @patch("app.api.v1.endpoints.oauth.redis_cache")
    async def test_desktop_callback_quotes_the_sealed_session_in_the_deep_link(
        self,
        mock_redis: MagicMock,
        mock_workos: MagicMock,
        mock_store: AsyncMock,
        client: AsyncClient,
    ):
        mock_redis.client = AsyncMock()
        mock_redis.client.getdel = AsyncMock(return_value="")
        mock_workos.return_value.user_management.authenticate_with_code.return_value = (
            _mock_auth_response(sealed_session="sealed/token+x")
        )
        mock_store.return_value = (USER_ID, False)
        response = await client.get(
            f"{OAUTH_BASE}/workos/desktop/callback?code=abc&state=xyz",
            follow_redirects=False,
        )
        assert response.headers["location"] == ("gaia://auth/callback?token=sealed%2Ftoken%2Bx")

    @patch("app.api.v1.endpoints.oauth.store_user_info", new_callable=AsyncMock)
    @patch("app.api.v1.endpoints.oauth.get_workos_client")
    async def test_the_desktop_app_gets_back_the_nonce_it_started_the_sign_in_with(
        self,
        mock_workos: MagicMock,
        mock_store: AsyncMock,
        client: AsyncClient,
        fake_redis: object,
    ):
        """Without it the app cannot tell its own sign-in from a link any page can open."""
        user_management = mock_workos.return_value.user_management
        user_management.get_authorization_url.return_value = "https://workos.example.com/desktop"
        user_management.authenticate_with_code.return_value = _mock_auth_response(
            sealed_session="sealed"
        )
        mock_store.return_value = (USER_ID, False)

        await client.get(
            f"{OAUTH_BASE}/login/workos/desktop?nonce=n%26%201", follow_redirects=False
        )
        state = user_management.get_authorization_url.call_args.kwargs["state"]
        response = await client.get(
            f"{OAUTH_BASE}/workos/desktop/callback?code=abc&state={state}",
            follow_redirects=False,
        )

        assert response.headers["location"] == "gaia://auth/callback?token=sealed&nonce=n%26%201"

    async def test_an_oversized_desktop_nonce_is_refused(self, client: AsyncClient):
        response = await client.get(f"{OAUTH_BASE}/login/workos/desktop?nonce={'n' * 65}")
        assert response.status_code == 422


@pytest.mark.parametrize("flow", ["mobile", "desktop", "web"])
@pytest.mark.parametrize("password", ["cookie-secret", None])
async def test_a_login_callback_seals_the_session_with_the_cookie_password_or_names_it(
    flow: str, password: str | None, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "WORKOS_COOKIE_PASSWORD", password)
    path = "workos/callback" if flow == "web" else f"workos/{flow}/callback"
    with (
        patch("app.api.v1.endpoints.oauth.redis_cache") as redis,
        patch("app.api.v1.endpoints.oauth.get_workos_client") as workos,
        patch("app.api.v1.endpoints.oauth.store_user_info", new_callable=AsyncMock) as store,
        patch("app.api.v1.endpoints.oauth.log") as log,
    ):
        redis.client = AsyncMock()
        redis.client.getdel.return_value = (
            _web_login_state_json("") if flow == "web" else "gaiamobile://auth/callback"
        )
        authenticate = workos.return_value.user_management.authenticate_with_code
        authenticate.return_value = _mock_auth_response()
        store.return_value = (USER_ID, False)
        await client.get(
            f"{OAUTH_BASE}/{path}?code=abc&state=xyz",
            headers=_web_nonce_headers() if flow == "web" else None,
            follow_redirects=False,
        )

    if password is None:
        assert log.error.call_args.kwargs["error"] == "WORKOS_COOKIE_PASSWORD is not set"
    else:
        authenticate.assert_called_once_with(
            code="abc", session={"seal_session": True, "cookie_password": password}
        )
