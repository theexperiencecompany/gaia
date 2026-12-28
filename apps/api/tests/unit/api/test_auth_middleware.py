"""Unit tests for the WorkOS auth middleware.

Tests cover session extraction from cookies and Authorization headers,
excluded paths, agent-only paths, session refresh cookie setting,
and the WorkOS session path.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Annotated
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from httpx2 import Response as TestClientResponse
from posthog.contexts import get_context_distinct_id
import pytest
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.testclient import TestClient

from app.api.v1.dependencies.oauth_dependencies import get_account_holder
from app.api.v1.middleware.activity import ActivityRecordingMiddleware
from app.api.v1.middleware.agent_auth import AgentTokenInfo
from app.api.v1.middleware.auth import (
    PostHogRequestContextMiddleware,
    WorkOSAuthMiddleware,
    get_current_user,
)
from app.api.v1.middleware.client_type import (
    BACKGROUND_REQUEST_ORIGIN,
    CLIENT_TYPE_HEADER,
    REQUEST_ORIGIN_HEADER,
)
from app.constants.analytics import AT_MOST_ONCE_TASK_NAME, POSTHOG_SESSION_HEADER
from app.constants.auth import (
    BOT_API_KEY_HEADER,
    DEV_USER_HEADER,
    DEV_USER_MISSING_HINT,
    SESSION_HINT_COOKIE,
    WOS_SESSION_COOKIE,
    WOS_SESSION_MAX_AGE_SECONDS,
)
from app.constants.connected_apps import CONNECTED_APP_AUTH_PROVIDER
from app.constants.error_codes import NOT_AUTHENTICATED
from app.constants.log_tags import LogTag
from app.core.exception_handlers import register_exception_handlers
from app.core.request_context import get_authenticated_user
from app.models.connected_app_models import ConnectedAppScope
from app.models.user_models import AuthenticatedUser, Impersonator, UserDocument
from app.services.analytics_service import capture
from app.services.connected_apps.access import ConnectedAppPrincipal
from app.services.turn_timings import TurnPhase, TurnStep, begin_turn_timings
from app.utils.auth_utils import clear_session_cookie
from app.utils.local_auth_utils import LOCAL_SESSION_COOKIE, SESSION_TTL_SECONDS
from shared.py.analytics import UserId
from shared.py.analytics.catalog.attribution import EntrySurface
from shared.py.analytics.catalog.chat import ChatMessageSubmitted
from tests.helpers import (
    captured_wide_event,
    session_hint_set_cookie,
    session_set_cookie,
    users_get,
)


@pytest.fixture(autouse=True)
def _no_dev_bypass(monkeypatch):
    """Pin off DEV_AUTH_BYPASS_EMAIL, which the developer's ambient .env may set and which would short-circuit the middleware before anything under test runs."""
    from app.config.settings import settings

    monkeypatch.setattr(settings, "DEV_AUTH_BYPASS_EMAIL", None)


# ---------------------------------------------------------------------------
# get_current_user dependency
# ---------------------------------------------------------------------------


class TestGetCurrentUser:
    def test_returns_user_from_request_state(self) -> None:
        request = MagicMock()
        user = AuthenticatedUser(user_id="u1", email="a@b.com")
        request.state.user = user
        result = get_current_user(request)
        assert result is user

    def test_returns_none_when_state_holds_something_else(self) -> None:
        """Only an AuthenticatedUser counts — a stray dict on state is nobody."""
        request = MagicMock()
        request.state.user = {"user_id": "u1"}
        assert get_current_user(request) is None

    def test_returns_none_when_no_user(self) -> None:
        request = MagicMock()
        # Simulate a request.state that has no 'user' attribute
        request.state = MagicMock(spec=[])
        result = get_current_user(request)
        assert result is None


# ---------------------------------------------------------------------------
# WorkOSAuthMiddleware — unit tests with a minimal ASGI app
# ---------------------------------------------------------------------------


def _build_test_app(middleware_kwargs: dict | None = None):
    """Create a minimal FastAPI app with WorkOSAuthMiddleware for testing."""
    from fastapi import FastAPI, Request

    app = FastAPI()

    @app.get("/health")
    async def health():
        return {"ok": True}

    @app.get("/api/v1/protected")
    async def protected(request: Request):
        user = getattr(request.state, "user", None)
        authed = getattr(request.state, "authenticated", False)
        return {"user": user, "authenticated": authed}

    @app.post("/api/v1/logout")
    async def logout(request: Request) -> Response:
        response = Response()
        clear_session_cookie(response, request, name=WOS_SESSION_COOKIE)
        return response

    @app.post("/api/v1/conversations/conv-1/messages")
    async def voice_send(request: Request):
        user = getattr(request.state, "user", None)
        authed = getattr(request.state, "authenticated", False)
        return {"user": user, "authenticated": authed}

    kwargs = middleware_kwargs or {}
    # Always provide a mock WorkOS client so we don't need real credentials
    if "workos_client" not in kwargs:
        kwargs["workos_client"] = MagicMock()
    app.add_middleware(WorkOSAuthMiddleware, **kwargs)
    return app


class TestWorkOSAuthMiddlewareExcludedPaths:
    """Requests to excluded paths should pass through without authentication."""

    def test_health_endpoint_skips_auth(self) -> None:
        app = _build_test_app()
        client = TestClient(app)
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"ok": True}

    @pytest.mark.parametrize("prefix", ["/api/v1/exports/XLSX", "/api/v1/exports/XLSX/"])
    def test_a_prefix_exclusion_trims_only_its_trailing_slash(self, prefix: str) -> None:
        middleware = WorkOSAuthMiddleware(
            app=MagicMock(), workos_client=MagicMock(), exclude_paths=[prefix]
        )

        assert middleware._is_excluded("/api/v1/exports/XLSX/report") is True
        assert middleware._is_excluded("/api/v1/exports/XLSXreport") is False

    def test_only_spending_a_connect_link_skips_the_session_not_its_preview(self) -> None:
        middleware = WorkOSAuthMiddleware(app=MagicMock(), workos_client=MagicMock())

        assert middleware._is_excluded("/api/v1/integrations/connect-link") is True
        assert middleware._is_excluded("/api/v1/integrations/connect-link/preview") is False

    def test_custom_exclude_paths(self) -> None:
        app = _build_test_app(middleware_kwargs={"exclude_paths": ["/health", "/api/v1/protected"]})
        client = TestClient(app)
        resp = client.get("/api/v1/protected")
        assert resp.status_code == 200
        # No auth was performed, so user is None
        assert resp.json()["user"] is None


class TestWorkOSAuthMiddlewareSessionAuth:
    """Session-based authentication via cookies and Authorization header."""

    def test_no_session_sets_unauthenticated(self) -> None:
        app = _build_test_app()
        client = TestClient(app)
        resp = client.get("/api/v1/protected")
        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is False
        assert data["user"] is None

    def test_cookie_session_authenticates(self) -> None:
        user_info = AuthenticatedUser(user_id="u1", email="a@b.com", name="Test")
        workos = MagicMock()
        app = _build_test_app({"workos_client": workos})
        with patch(
            "app.api.v1.middleware.auth.authenticate_workos_session",
            new_callable=AsyncMock,
            return_value=(user_info, None),
        ) as authenticate:
            client = TestClient(app)
            client.cookies.set("wos_session", "sealed_tok")
            resp = client.get("/api/v1/protected")
        authenticate.assert_awaited_once_with(session_token="sealed_tok", workos_client=workos)
        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is True
        assert data["user"]["email"] == "a@b.com"

    def test_bearer_header_fallback(self) -> None:
        user_info = AuthenticatedUser(user_id="u2", email="b@c.com", name="User2")
        app = _build_test_app()
        with patch(
            "app.api.v1.middleware.auth.authenticate_workos_session",
            new_callable=AsyncMock,
            return_value=(user_info, None),
        ):
            client = TestClient(app)
            resp = client.get(
                "/api/v1/protected",
                headers={"Authorization": "Bearer some_token"},
            )
        assert resp.status_code == 200
        assert resp.json()["authenticated"] is True

    def test_failed_session_sets_auth_failure_state(self) -> None:
        app = _build_test_app()
        with patch(
            "app.api.v1.middleware.auth.authenticate_workos_session",
            new_callable=AsyncMock,
            return_value=(None, None),
        ):
            client = TestClient(app)
            client.cookies.set("wos_session", "bad_tok")
            resp = client.get("/api/v1/protected")
        assert resp.status_code == 200
        assert resp.json()["authenticated"] is False

    def test_auth_exception_does_not_block_request(self) -> None:
        app = _build_test_app()
        with patch(
            "app.api.v1.middleware.auth.authenticate_workos_session",
            new_callable=AsyncMock,
            side_effect=RuntimeError("WorkOS error"),
        ):
            client = TestClient(app)
            client.cookies.set("wos_session", "tok")
            resp = client.get("/api/v1/protected")
        # Request should still go through, just unauthenticated
        assert resp.status_code == 200
        assert resp.json()["authenticated"] is False


@pytest.fixture
def _hosted_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config.settings import settings

    monkeypatch.setattr(settings, "HOST", "https://api.heygaia.io")
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://heygaia.io")


HOSTED_HINT = session_hint_set_cookie(
    WOS_SESSION_MAX_AGE_SECONDS, secure=False, domain=".heygaia.io"
)


def _get_protected(
    session: tuple[AuthenticatedUser | None, str | None] | Exception, cookies: dict[str, str]
) -> TestClientResponse:
    authenticate = (
        AsyncMock(side_effect=session)
        if isinstance(session, Exception)
        else AsyncMock(return_value=session)
    )
    with patch("app.api.v1.middleware.auth.authenticate_workos_session", authenticate):
        client = TestClient(_build_test_app())
        for name, value in cookies.items():
            client.cookies.set(name, value)
        return client.get("/api/v1/protected")


@pytest.mark.usefixtures("_hosted_urls")
class TestSessionHint:
    USER = AuthenticatedUser(user_id="u1", email="a@b.com", name="Test")

    def test_a_refreshed_session_reissues_its_hint(self) -> None:
        resp = _get_protected((self.USER, "fresh_tok"), {WOS_SESSION_COOKIE: "old_tok"})

        assert resp.headers.get_list("set-cookie") == [
            session_set_cookie(
                WOS_SESSION_COOKIE, "fresh_tok", WOS_SESSION_MAX_AGE_SECONDS, secure=False
            ),
            HOSTED_HINT,
        ]

    def test_a_session_from_before_the_hint_gets_one(self) -> None:
        resp = _get_protected((self.USER, None), {WOS_SESSION_COOKIE: "tok"})

        assert resp.headers.get_list("set-cookie") == [HOSTED_HINT]

    def test_a_session_that_has_its_hint_sets_nothing(self) -> None:
        resp = _get_protected(
            (self.USER, None), {WOS_SESSION_COOKIE: "tok", SESSION_HINT_COOKIE: "1"}
        )

        assert resp.headers.get_list("set-cookie") == []

    @pytest.mark.parametrize(
        "cookies",
        [{WOS_SESSION_COOKIE: "expired_tok", SESSION_HINT_COOKIE: "1"}, {SESSION_HINT_COOKIE: "1"}],
        ids=["rejected-session", "no-session"],
    )
    def test_a_hint_without_a_live_session_is_dropped(self, cookies: dict[str, str]) -> None:
        resp = _get_protected((None, None), cookies)

        (cleared,) = resp.headers.get_list("set-cookie")
        assert cleared.startswith(f'{SESSION_HINT_COOKIE}=""; Domain=.heygaia.io;')
        assert "Max-Age=0" in cleared

    def test_a_route_that_clears_the_session_is_not_handed_a_fresh_hint(self) -> None:
        with patch(
            "app.api.v1.middleware.auth.authenticate_workos_session",
            AsyncMock(return_value=(self.USER, None)),
        ):
            client = TestClient(_build_test_app())
            client.cookies.set(WOS_SESSION_COOKIE, "tok")
            resp = client.post("/api/v1/logout")

        cookies = resp.headers.get_list("set-cookie")
        assert [c.split("=", 1)[0] for c in cookies] == [WOS_SESSION_COOKIE, SESSION_HINT_COOKIE]
        assert "Max-Age=0" in cookies[1]

    def test_a_transient_auth_error_keeps_the_hint(self) -> None:
        resp = _get_protected(
            RuntimeError("WorkOS down"), {WOS_SESSION_COOKIE: "tok", SESSION_HINT_COOKIE: "1"}
        )

        assert resp.headers.get_list("set-cookie") == []


class TestWorkOSAuthMiddlewareAgentAuth:
    """Agent-only paths use JWT agent tokens when no session is present."""

    def test_agent_token_authenticates_on_agent_path(self) -> None:
        app = _build_test_app()
        user_doc = UserDocument.model_validate(
            {
                "id": "507f1f77bcf86cd799439011",
                "email": "agent@test.com",
                "name": "Agent User",
            }
        )
        with (
            patch(
                "app.api.v1.middleware.auth.verify_agent_token",
                return_value=AgentTokenInfo(user_id="507f1f77bcf86cd799439011"),
            ),
            patch(
                "app.api.v1.middleware.auth.user_repository.get",
                new_callable=AsyncMock,
                return_value=user_doc,
            ),
        ):
            client = TestClient(app)
            resp = client.post(
                "/api/v1/conversations/conv-1/messages",
                headers={"Authorization": "Bearer agent_jwt_token"},
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["authenticated"] is True
        assert data["user"]["impersonated"] is True
        assert data["user"]["auth_provider"] == "workos"

    def test_agent_token_invalid_returns_unauthenticated(self) -> None:
        app = _build_test_app()
        with patch(
            "app.api.v1.middleware.auth.verify_agent_token",
            return_value=None,
        ):
            client = TestClient(app)
            resp = client.post(
                "/api/v1/conversations/conv-1/messages",
                headers={"Authorization": "Bearer bad_token"},
            )
        assert resp.status_code == 200
        assert resp.json()["authenticated"] is False

    def test_agent_token_user_not_in_db(self) -> None:
        app = _build_test_app()
        with (
            patch(
                "app.api.v1.middleware.auth.verify_agent_token",
                return_value=AgentTokenInfo(user_id="507f1f77bcf86cd799439011"),
            ),
            patch(
                "app.api.v1.middleware.auth.user_repository.get",
                new_callable=AsyncMock,
                return_value=None,
            ),
        ):
            client = TestClient(app)
            resp = client.post(
                "/api/v1/conversations/conv-1/messages",
                headers={"Authorization": "Bearer agent_jwt_token"},
            )
        assert resp.status_code == 200
        assert resp.json()["authenticated"] is False

    def test_agent_token_invalid_user_id_format(self) -> None:
        app = _build_test_app()
        with patch(
            "app.api.v1.middleware.auth.verify_agent_token",
            return_value=AgentTokenInfo(user_id="not-an-objectid"),
        ):
            client = TestClient(app)
            resp = client.post(
                "/api/v1/conversations/conv-1/messages",
                headers={"Authorization": "Bearer agent_jwt"},
            )
        assert resp.status_code == 200
        # Invalid ObjectId format should not crash
        assert resp.json()["authenticated"] is False


def _bare_request(
    path: str = "/api/v1/conversations/conv-1/messages",
    method: str = "GET",
    headers: dict[str, str] | None = None,
):
    """Build a Request with just the pieces the middleware touches, no ASGI stack.

    Helpers run directly, not through TestClient, and the default path is the
    voice worker's send: elsewhere an agent token is declined, so an
    ordinary path would silently assert nothing.
    """
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    request = Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": raw,
            "scheme": "http",
            "server": ("testserver", 80),
            "state": {},
        }
    )
    # Seeded the way dispatch() seeds it before delegating, so "left alone"
    # means the same thing here as it does in production.
    request.state.user = None
    request.state.authenticated = False
    request.state.new_session = None
    return request


def _middleware() -> WorkOSAuthMiddleware:
    return WorkOSAuthMiddleware(app=MagicMock(), workos_client=MagicMock())


class TestExcludedShareDownloads:
    def test_share_downloads_never_reach_session_authentication(self) -> None:
        # Composio fetches these server-side with no session at all; the token in
        # the query string is the credential. A wrong entry here would put every
        # fetch through WorkOS session handling it can never satisfy.
        app = _build_test_app()

        @app.get("/api/v1/files/s/{filename}")
        async def shared(filename: str):
            return {"ok": True}

        with patch.object(
            WorkOSAuthMiddleware, "_authenticate_wos_session", new_callable=AsyncMock
        ) as authenticate:
            client = TestClient(app)
            client.cookies.set("wos_session", "tok")
            resp = client.get("/api/v1/files/s/report.pdf?token=t")

        assert resp.status_code == 200
        assert authenticate.called is False


class TestExcludedSandboxCallbacks:
    @pytest.mark.parametrize("path", ["/api/v1/sandbox/execute", "/api/v1/sandbox/tool-schema"])
    def test_sandbox_callbacks_never_reach_session_authentication(self, path: str) -> None:
        # The E2B script has no session; its HMAC run token is the credential.
        app = _build_test_app()

        @app.post(path)
        async def callback() -> dict[str, bool]:
            return {"ok": True}

        with patch.object(
            WorkOSAuthMiddleware, "_authenticate_wos_session", new_callable=AsyncMock
        ) as authenticate:
            client = TestClient(app)
            client.cookies.set("wos_session", "tok")
            resp = client.post(path)

        assert resp.status_code == 200
        assert authenticate.called is False


class TestAuthenticateWosSessionDirectly:
    async def test_the_session_from_the_request_is_what_gets_verified(self) -> None:
        request = _bare_request()
        with patch(
            "app.api.v1.middleware.auth.authenticate_workos_session",
            new_callable=AsyncMock,
            return_value=({"user_id": "u1"}, None),
        ) as verify:
            await _middleware()._authenticate_wos_session(request, "session-token")

        assert verify.call_args.kwargs["session_token"] == "session-token"
        assert request.state.authenticated is True

    def test_the_dispatch_hands_the_cookie_through_untouched(self) -> None:
        app = _build_test_app()
        with patch.object(
            WorkOSAuthMiddleware, "_authenticate_wos_session", new_callable=AsyncMock
        ) as authenticate:
            client = TestClient(app)
            client.cookies.set("wos_session", "cookie-token")
            client.get("/api/v1/protected")

        assert authenticate.call_args.args[1] == "cookie-token"

    async def test_a_rejected_session_is_flagged_for_the_route_layer(self) -> None:
        # The middleware cannot log here (wrong context), so this exact value on
        # request.state is the only handoff — the route matches on it.
        request = _bare_request()
        with patch(
            "app.api.v1.middleware.auth.authenticate_workos_session",
            new_callable=AsyncMock,
            return_value=(None, None),
        ):
            await _middleware()._authenticate_wos_session(request, "bad")

        assert request.state.auth_failure == "invalid_or_expired_session"
        assert request.state.authenticated is False

    async def test_a_broken_verifier_is_recorded_with_the_request_it_broke_on(
        self,
    ) -> None:
        # The request continues unauthenticated by design, so the event is the
        # only evidence WorkOS failed rather than the user being logged out.
        request = _bare_request(path="/api/v1/protected", method="POST")
        with patch(
            "app.api.v1.middleware.auth.authenticate_workos_session",
            new_callable=AsyncMock,
            side_effect=RuntimeError("WorkOS down"),
        ):
            async with captured_wide_event() as event:
                await _middleware()._authenticate_wos_session(request, "tok")

        (error,) = event["errors"]
        assert "auth_middleware_error" in error["msg"]
        assert error["auth_failure"] == "RuntimeError"
        assert error["error"] == "WorkOS down"
        assert error["path"] == "/api/v1/protected"
        assert error["method"] == "POST"
        assert error["session_present"] is True
        assert request.state.authenticated is False


class TestAuthenticateAgentTokenDirectly:
    async def test_a_request_without_an_authorization_header_is_a_noop(self) -> None:
        request = _bare_request()
        with patch("app.api.v1.middleware.auth.verify_agent_token") as verify:
            await _middleware()._authenticate_agent_token(request, auth_provider="workos")

        assert verify.called is False
        assert request.state.authenticated is False

    async def test_a_non_bearer_authorization_header_is_a_noop(self) -> None:
        request = _bare_request(headers={"Authorization": "Basic dXNlcjpwYXNz"})
        with patch("app.api.v1.middleware.auth.verify_agent_token") as verify:
            await _middleware()._authenticate_agent_token(request, auth_provider="workos")

        assert verify.called is False

    async def test_only_the_credential_is_verified_not_the_scheme(self) -> None:
        # Everything after the first space is the token; splitting anywhere else
        # hands the verifier a fragment and every agent request stops working.
        request = _bare_request(headers={"Authorization": "Bearer aaa bbb"})
        with patch("app.api.v1.middleware.auth.verify_agent_token", return_value=None) as verify:
            await _middleware()._authenticate_agent_token(request, auth_provider="workos")

        assert verify.call_args.args == ("aaa bbb",)

    async def test_the_credential_is_taken_verbatim_after_the_first_space(self) -> None:
        # Split on a literal single space, not whitespace runs: "Bearer  jwt"
        # verifies " jwt" and fails; loosening to a whitespace split would
        # accept headers we reject today.
        request = _bare_request(headers={"Authorization": "Bearer  jwt"})
        with patch("app.api.v1.middleware.auth.verify_agent_token", return_value=None) as verify:
            await _middleware()._authenticate_agent_token(request, auth_provider="workos")

        assert verify.call_args.args == (" jwt",)

    async def test_the_user_named_in_the_token_is_the_one_looked_up(self) -> None:
        request = _bare_request(headers={"Authorization": "Bearer jwt"})
        with (
            patch(
                "app.api.v1.middleware.auth.verify_agent_token",
                return_value=AgentTokenInfo(user_id="507f1f77bcf86cd799439011"),
            ),
            patch(
                "app.api.v1.middleware.auth.user_repository.get",
                new_callable=AsyncMock,
                return_value=None,
            ) as get_user,
        ):
            await _middleware()._authenticate_agent_token(request, auth_provider="workos")

        assert get_user.call_args.args == ("507f1f77bcf86cd799439011",)

    async def test_a_failed_user_lookup_is_recorded_on_the_wide_event(self) -> None:
        request = _bare_request(headers={"Authorization": "Bearer jwt"})
        with (
            patch(
                "app.api.v1.middleware.auth.verify_agent_token",
                return_value=AgentTokenInfo(user_id="not-an-objectid"),
            ),
            patch(
                "app.api.v1.middleware.auth.user_repository.get",
                new_callable=AsyncMock,
                side_effect=ValueError("bad ObjectId"),
            ),
        ):
            async with captured_wide_event() as event:
                await _middleware()._authenticate_agent_token(request, auth_provider="workos")

        (error,) = event["errors"]
        assert "Invalid user_id in agent token" in error["msg"]
        assert error["error_type"] == "ValueError"
        assert error["error"] == "bad ObjectId"
        assert request.state.authenticated is False

    async def test_the_agent_context_is_marked_workos_and_impersonated(self) -> None:
        # Downstream reads auth_provider to decide which identity it is holding;
        # impersonated=True is what tells it this is an agent acting as the user.
        request = _bare_request(headers={"Authorization": "Bearer jwt"})
        user_doc = UserDocument.model_validate(
            {"id": "507f1f77bcf86cd799439011", "email": "agent@test.com", "name": "Agent"}
        )
        with (
            patch(
                "app.api.v1.middleware.auth.verify_agent_token",
                return_value=AgentTokenInfo(user_id="507f1f77bcf86cd799439011"),
            ),
            patch(
                "app.api.v1.middleware.auth.user_repository.get",
                new_callable=AsyncMock,
                return_value=user_doc,
            ),
        ):
            await _middleware()._authenticate_agent_token(request, auth_provider="workos")

        assert request.state.authenticated is True
        assert request.state.user.auth_provider == "workos"
        assert request.state.user.impersonated is True


# PostHogRequestContextMiddleware is the identity every authenticated capture
# inherits; a wrong or missing id lands events on the wrong profile and
# breaks cross-surface funnel joins.

GAIA_USER_ID = "6812f0b3c9a14e2b7d5a91cc"
CHAT_TURN = ChatMessageSubmitted(source="web", has_files=False, stream_id="s-1", is_retry=False)
REQUEST_PATH = "/api/v1/notes"


async def _noop_asgi(scope, receive, send) -> None:  # pragma: no cover - never called
    """BaseHTTPMiddleware requires an inner app; dispatch is driven directly."""


def _authenticated_request(user: AuthenticatedUser | None) -> Request:
    """Build a plain GET carrying state.user exactly as WorkOSAuthMiddleware leaves it."""
    request = Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "server": ("testserver", 80),
            "path": REQUEST_PATH,
            "raw_path": REQUEST_PATH.encode(),
            "query_string": b"",
            "headers": [],
            "client": ("testclient", 50000),
        }
    )
    if user is not None:
        request.state.user = user
    return request


async def _dispatch(request: Request) -> tuple[Response, dict]:
    """Run the middleware over request, reporting what the route saw.

    downstream records the identity a capture inside the handler would be
    attributed to, plus the path the handler could still read — the middleware
    must hand the route its own request, not a substitute.
    """
    downstream: dict = {}

    async def call_next(forwarded: Request) -> Response:
        downstream["distinct_id"] = get_context_distinct_id()
        downstream["path"] = forwarded.url.path
        return PlainTextResponse("handler ran")

    middleware = PostHogRequestContextMiddleware(app=_noop_asgi)
    response = await middleware.dispatch(request, call_next)
    return response, downstream


class TestPostHogRequestContextIdentity:
    async def test_authenticated_request_is_identified_by_gaia_user_id(
        self, posthog_provider
    ) -> None:
        """A capture in the route handler is attributed to the stable user id, with no call site repeating it."""
        posthog_provider(available=True, client=object())

        response, downstream = await _dispatch(
            _authenticated_request(AuthenticatedUser(user_id=GAIA_USER_ID))
        )

        assert downstream["distinct_id"] == GAIA_USER_ID
        assert downstream["path"] == REQUEST_PATH
        assert response.body == b"handler ran"

    async def test_identity_does_not_leak_past_the_request(self, posthog_provider) -> None:
        """The context is per-request; work after it must not inherit the user."""
        posthog_provider(available=True, client=object())

        await _dispatch(_authenticated_request(AuthenticatedUser(user_id=GAIA_USER_ID)))

        assert get_context_distinct_id() is None

    async def test_unauthenticated_request_is_not_identified(self, posthog_provider) -> None:
        """Nobody to attribute to — the request must stay personless rather than binding "None" as a distinct_id."""
        posthog_provider(available=True, client=object())

        response, downstream = await _dispatch(_authenticated_request(None))

        assert downstream["distinct_id"] is None
        assert downstream["path"] == REQUEST_PATH
        assert response.body == b"handler ran"

    async def test_user_without_a_user_id_is_not_identified(self, posthog_provider) -> None:
        """A user document missing the id is still nobody — never identify ""."""
        posthog_provider(available=True, client=object())

        _, downstream = await _dispatch(
            _authenticated_request(AuthenticatedUser(user_id="", email="a@b.com"))
        )

        assert downstream["distinct_id"] is None

    async def test_request_is_served_when_posthog_is_unavailable(self, posthog_provider) -> None:
        """Analytics is never load-bearing: no token configured still serves the route."""
        posthog_provider(available=False, client=object())

        response, downstream = await _dispatch(
            _authenticated_request(AuthenticatedUser(user_id=GAIA_USER_ID))
        )

        assert downstream["distinct_id"] is None
        assert downstream["path"] == REQUEST_PATH
        assert response.body == b"handler ran"

    async def test_request_is_served_when_the_posthog_client_is_none(
        self, posthog_provider
    ) -> None:
        """An available-but-unbuilt provider resolves to None; identifying against no client would raise inside every authenticated request."""
        posthog_provider(available=True, client=None)

        response, downstream = await _dispatch(
            _authenticated_request(AuthenticatedUser(user_id=GAIA_USER_ID))
        )

        assert downstream["distinct_id"] is None
        assert downstream["path"] == REQUEST_PATH
        assert response.body == b"handler ran"

    def test_identity_is_bound_through_the_real_asgi_stack(self, posthog_provider) -> None:
        """Proves the middleware still binds identity when Starlette runs it for real, not just via direct dispatch."""
        posthog_provider(available=True, client=object())
        seen: dict = {}

        app = FastAPI()

        class _AuthenticateEveryone(BaseHTTPMiddleware):
            async def dispatch(self, request, call_next):
                request.state.user = AuthenticatedUser(user_id=GAIA_USER_ID)
                return await call_next(request)

        app.add_middleware(PostHogRequestContextMiddleware)
        app.add_middleware(_AuthenticateEveryone)

        @app.get("/notes")
        async def notes() -> dict:
            seen["distinct_id"] = get_context_distinct_id()
            return {"ok": True}

        assert TestClient(app).get("/notes").status_code == 200
        assert seen["distinct_id"] == GAIA_USER_ID


def _route_events(events: list[dict]) -> list[dict]:
    """Return the events the route captured, without the user:active mark a user's chat turn adds."""
    return [event for event in events if event["event"] == ChatMessageSubmitted.event]


class TestPostHogSessionJoin:
    """The browser's X-PostHog-Session-Id lands on every server event of its request.

    Without it a server event joins no session, so replay cannot show the
    click that caused it.
    """

    @staticmethod
    def _app(user: AuthenticatedUser | None) -> FastAPI:
        app = FastAPI()

        class _Authenticate(BaseHTTPMiddleware):
            async def dispatch(
                self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
            ) -> Response:
                if user is not None:
                    request.state.user = user
                return await call_next(request)

        app.add_middleware(PostHogRequestContextMiddleware)
        app.add_middleware(_Authenticate)

        @app.post("/notes")
        async def notes() -> dict:
            capture(UserId(GAIA_USER_ID), CHAT_TURN)
            return {"ok": True}

        return app

    def test_session_header_reaches_an_authenticated_capture(
        self, posthog_events: list[dict[str, object]]
    ) -> None:
        client = TestClient(self._app(AuthenticatedUser(user_id=GAIA_USER_ID)))

        client.post("/notes", headers={POSTHOG_SESSION_HEADER: "sess-1"})

        [event] = _route_events(posthog_events)
        assert event["distinct_id"] == GAIA_USER_ID
        assert event["properties"]["$session_id"] == "sess-1"

    def test_session_header_reaches_an_explicit_capture_on_an_unauthenticated_route(
        self, posthog_events: list[dict[str, object]]
    ) -> None:
        client = TestClient(self._app(None))

        client.post("/notes", headers={POSTHOG_SESSION_HEADER: "sess-2"})

        [event] = _route_events(posthog_events)
        assert event["properties"]["$session_id"] == "sess-2"

    def test_no_header_means_no_session(self, posthog_events: list[dict[str, object]]) -> None:
        client = TestClient(self._app(AuthenticatedUser(user_id=GAIA_USER_ID)))

        client.post("/notes")

        [event] = _route_events(posthog_events)
        assert "$session_id" not in event["properties"]


IMPERSONATOR = Impersonator(email="staff@heygaia.io", reason="Support ticket 42")


@pytest.mark.usefixtures("recorded_activity")
class TestRequestAttribution:
    """Each request is attributed once, by the middleware, from how it authenticated and who sent it."""

    @staticmethod
    def _client(state: dict[str, object]) -> TestClient:
        return TestClient(TestRequestAttribution._app(state))

    @staticmethod
    async def _post_in_loop(state: dict[str, object], headers: dict[str, str]) -> None:
        """Post on the test's own loop, so the user:active gate reaches the per-test fake Redis."""
        transport = ASGITransport(app=TestRequestAttribution._app(state))
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            await client.post("/api/v1/conversations/conv-1/messages", headers=headers)
        await asyncio.gather(
            *(task for task in asyncio.all_tasks() if task.get_name() == AT_MOST_ONCE_TASK_NAME)
        )

    @staticmethod
    def _app(state: dict[str, object]) -> FastAPI:
        app = FastAPI()

        class _Authenticate(BaseHTTPMiddleware):
            async def dispatch(self, request, call_next):
                for key, value in state.items():
                    setattr(request.state, key, value)
                return await call_next(request)

        # In the app's order: activity inside the context PostHog's middleware binds.
        app.add_middleware(ActivityRecordingMiddleware)
        app.add_middleware(PostHogRequestContextMiddleware)
        app.add_middleware(_Authenticate)

        @app.post("/api/v1/conversations/conv-1/messages")
        @app.post("/api/v1/payments/webhooks/dodo")
        @app.post("/api/v1/sandbox/execute")
        @app.post("/api/v1/sandbox/tool-schema")
        @app.post("/mcp")
        async def route() -> dict:
            capture(UserId(GAIA_USER_ID), CHAT_TURN)
            return {"ok": True}

        return app

    @staticmethod
    def _attribution(events: list[dict]) -> tuple[object, object, object]:
        [event] = _route_events(events)
        props = event["properties"]
        return props["actor"], props["trigger"], props["surface"]

    def test_a_web_chat_turn_is_the_users_own_interactive_web_action(self, posthog_events):
        user = AuthenticatedUser(user_id=GAIA_USER_ID)
        self._client({"user": user}).post("/api/v1/conversations/conv-1/messages")

        assert self._attribution(posthog_events) == ("user", "interactive", "web")

    @pytest.mark.parametrize("app", ["desktop", "mobile"])
    def test_each_app_is_its_own_surface(self, posthog_events, app: str):
        user = AuthenticatedUser(user_id=GAIA_USER_ID)
        self._client({"user": user}).post(
            "/api/v1/conversations/conv-1/messages", headers={CLIENT_TYPE_HEADER: app}
        )

        assert self._attribution(posthog_events) == ("user", "interactive", app)

    def test_a_bot_request_is_the_bot_surface(self, posthog_events):
        user = AuthenticatedUser(user_id=GAIA_USER_ID, bot_authenticated=True)
        self._client({"user": user, "bot_api_key_valid": True}).post(
            "/api/v1/conversations/conv-1/messages"
        )

        assert self._attribution(posthog_events) == ("user", "interactive", "bot")

    def test_the_voice_workers_agent_token_is_the_voice_surface(self, posthog_events):
        user = AuthenticatedUser(user_id=GAIA_USER_ID, impersonated=True)
        self._client({"user": user}).post("/api/v1/conversations/conv-1/messages")

        assert self._attribution(posthog_events) == ("user", "interactive", "voice")

    @pytest.mark.usefixtures("fake_redis")
    async def test_an_automatic_client_request_is_not_the_users_action(self, posthog_events):
        """An idle tab's poll must never mark its user active for the day."""
        user = AuthenticatedUser(user_id=GAIA_USER_ID)
        await self._post_in_loop(
            {"user": user},
            {REQUEST_ORIGIN_HEADER: BACKGROUND_REQUEST_ORIGIN, CLIENT_TYPE_HEADER: "desktop"},
        )

        assert self._attribution(posthog_events) == ("agent", "system", "desktop")
        assert [e for e in posthog_events if e["event"] == "user:active"] == []

    @pytest.mark.usefixtures("fake_redis")
    async def test_a_users_own_request_still_marks_them_active(self, posthog_events):
        user = AuthenticatedUser(user_id=GAIA_USER_ID)
        await self._post_in_loop({"user": user}, {})

        [mark] = [e for e in posthog_events if e["event"] == "user:active"]
        assert mark["distinct_id"] == GAIA_USER_ID

    @pytest.mark.usefixtures("fake_redis")
    async def test_staff_impersonating_the_user_act_as_staff_and_never_mark_them_active(
        self, posthog_events
    ):
        user = AuthenticatedUser(user_id=GAIA_USER_ID, impersonator=IMPERSONATOR)
        await self._post_in_loop({"user": user}, {})

        assert self._attribution(posthog_events) == ("staff", "interactive", "web")
        assert [e for e in posthog_events if e["event"] == "user:active"] == []

    def test_a_webhook_is_the_workers_not_the_users(self, posthog_events):
        self._client({}).post("/api/v1/payments/webhooks/dodo")

        assert self._attribution(posthog_events) == ("agent", "webhook", "worker")

    @pytest.mark.parametrize("path", ["/api/v1/sandbox/execute", "/api/v1/sandbox/tool-schema"])
    def test_a_sandbox_script_callback_is_the_agents_work_not_the_users(self, posthog_events, path):
        """Regression: a script's callback carries no session or header, so it read as the user on the web."""
        self._client({}).post(path)

        assert self._attribution(posthog_events) == ("agent", "system", "worker")

    def test_a_connected_apps_call_is_its_models_work_on_the_mcp_surface(self, posthog_events):
        principal = ConnectedAppPrincipal(
            grant_id="grant-1",
            user_id=GAIA_USER_ID,
            client_id="7b4f2d3e-1a2b-4c5d-8e9f-0a1b2c3d4e5f",
            scopes=frozenset({ConnectedAppScope.READ}),
        )
        user = AuthenticatedUser(user_id=GAIA_USER_ID, auth_provider=CONNECTED_APP_AUTH_PROVIDER)
        self._client({"user": user, "connected_app": principal}).post("/mcp")

        assert self._attribution(posthog_events) == ("agent", "interactive", "mcp")

    def test_a_malformed_session_header_joins_no_session(self, posthog_events):
        user = AuthenticatedUser(user_id=GAIA_USER_ID)
        with patch("app.api.v1.middleware.auth.log") as mock_log:
            self._client({"user": user}).post(
                "/api/v1/conversations/conv-1/messages",
                headers={POSTHOG_SESSION_HEADER: "not a session"},
            )

        [event] = _route_events(posthog_events)
        assert "$session_id" not in event["properties"]
        # The rejection is logged by shape only: the header's value never reaches the log.
        mock_log.warning.assert_called_once_with("posthog_session_header_rejected", length=13)


class TestActivityRecording:
    """Activity is recorded exactly where a request is attributed to its user, on its surface."""

    _app = staticmethod(TestRequestAttribution._app)

    def _post(self, state: dict[str, object], headers: dict[str, str] | None = None) -> None:
        TestClient(self._app(state)).post("/api/v1/chat-stream", headers=headers or {})

    def test_a_web_request_records_the_user_on_the_web_surface(self, recorded_activity):
        self._post({"user": AuthenticatedUser(user_id=GAIA_USER_ID)})

        recorded_activity.assert_awaited_once_with(GAIA_USER_ID, EntrySurface.WEB)

    def test_a_bot_message_records_the_user_as_active(self, recorded_activity):
        """Regression: only a WorkOS web session bumped last_active_at, so bot-only users read as inactive."""
        user = AuthenticatedUser(user_id=GAIA_USER_ID, bot_authenticated=True)
        self._post({"user": user, "bot_api_key_valid": True})

        recorded_activity.assert_awaited_once_with(GAIA_USER_ID, EntrySurface.BOT)

    def test_a_voice_turn_records_the_user_on_the_voice_surface(self, recorded_activity):
        self._post({"user": AuthenticatedUser(user_id=GAIA_USER_ID, impersonated=True)})

        recorded_activity.assert_awaited_once_with(GAIA_USER_ID, EntrySurface.VOICE)

    def test_an_impersonated_request_records_nothing(self, recorded_activity):
        """Staff viewing an account is not its user using GAIA."""
        self._post({"user": AuthenticatedUser(user_id=GAIA_USER_ID, impersonator=IMPERSONATOR)})

        recorded_activity.assert_not_awaited()

    def test_an_automatic_client_request_records_nothing(self, recorded_activity):
        """An open tab polling in the background is not its user acting."""
        self._post(
            {"user": AuthenticatedUser(user_id=GAIA_USER_ID)},
            {REQUEST_ORIGIN_HEADER: BACKGROUND_REQUEST_ORIGIN},
        )

        recorded_activity.assert_not_awaited()

    def test_an_anonymous_request_records_nothing(self, recorded_activity):
        self._post({})

        recorded_activity.assert_not_awaited()


class TestDevBypassWithoutAUser:
    """A bypass target with no user row fails loud, as the one envelope."""

    def test_the_401_names_the_target_and_how_to_mint_it(self, monkeypatch) -> None:
        from app.config.settings import settings

        monkeypatch.setattr(settings, "ENV", "development")
        monkeypatch.setattr(settings, "DEV_AUTH_BYPASS_EMAIL", "dev@example.com")
        app = _build_test_app()
        with patch(
            "app.api.v1.middleware.auth.resolve_dev_bypass_user",
            new_callable=AsyncMock,
            return_value=("ghost@example.com", None),
        ):
            resp = TestClient(app).get("/api/v1/protected")

        assert resp.status_code == 401
        assert resp.json() == {
            "message": f"No GAIA user exists for 'ghost@example.com' — {DEV_USER_MISSING_HINT}",
            "code": NOT_AUTHENTICATED,
        }


class TestDevBypassWithAUser:
    """The bypass resolves the requested user and hands the route a dev-bypass context."""

    _USER = UserDocument.model_validate(
        {"id": "507f1f77bcf86cd799439011", "email": "alice@example.com", "name": "Alice"}
    )

    @pytest.fixture(autouse=True)
    def _bypass_on(self, monkeypatch) -> None:
        from app.config.settings import settings

        monkeypatch.setattr(settings, "ENV", "development")
        monkeypatch.setattr(settings, "DEV_AUTH_BYPASS_EMAIL", "dev@example.com")

    def test_the_impersonated_user_is_looked_up_and_marked_dev_bypass(self) -> None:
        app = _build_test_app()
        with patch(
            "app.utils.auth_utils.user_repository.get_by_email",
            new_callable=AsyncMock,
            return_value=self._USER,
        ) as get_by_email:
            resp = TestClient(app).get(
                "/api/v1/protected", headers={DEV_USER_HEADER: "alice@example.com"}
            )

        assert get_by_email.call_args.args == ("alice@example.com",)
        user = resp.json()["user"]
        assert resp.json()["authenticated"] is True
        assert (user["user_id"], user["email"]) == ("507f1f77bcf86cd799439011", "alice@example.com")
        assert (user["auth_provider"], user["dev_bypass"], user["impersonated"]) == (
            "workos",
            True,
            False,
        )

    def test_a_bot_request_is_left_for_bot_auth_to_identify(self) -> None:
        """Regression (live test): the bypass overrode the bot session token, so a bot followed as the dev user."""
        app = _build_test_app()
        with patch(
            "app.utils.auth_utils.user_repository.get_by_email",
            new_callable=AsyncMock,
            return_value=self._USER,
        ) as get_by_email:
            resp = TestClient(app).get("/api/v1/protected", headers={BOT_API_KEY_HEADER: "bot-key"})

        get_by_email.assert_not_awaited()
        assert resp.json() == {"user": None, "authenticated": False}

    @pytest.mark.usefixtures("_hosted_urls")
    def test_the_bypass_user_gets_the_signed_in_hint_once(self) -> None:
        with patch(
            "app.utils.auth_utils.user_repository.get_by_email",
            new_callable=AsyncMock,
            return_value=self._USER,
        ):
            client = TestClient(_build_test_app())
            first = client.get("/api/v1/protected")
            client.cookies.set(SESSION_HINT_COOKIE, "1")
            second = client.get("/api/v1/protected")

        assert first.headers.get_list("set-cookie") == [HOSTED_HINT]
        assert second.headers.get_list("set-cookie") == []

    def test_the_bypass_user_is_published_to_the_request_context(self) -> None:
        app = _build_test_app()

        @app.get("/api/v1/whoami")
        async def whoami() -> dict:
            user = get_authenticated_user()
            return {"user_id": user.user_id if user else None}

        with patch(
            "app.utils.auth_utils.user_repository.get_by_email",
            new_callable=AsyncMock,
            return_value=self._USER,
        ):
            resp = TestClient(app).get("/api/v1/whoami")

        assert resp.json() == {"user_id": "507f1f77bcf86cd799439011"}


class TestDevBypassLeavesWorkOSSignInPublic:
    @pytest.mark.regression
    @pytest.mark.parametrize(
        "path",
        [
            "/api/v1/oauth/login/workos",
            "/api/v1/oauth/login/workos/desktop",
            "/api/v1/oauth/workos/callback",
            "/api/v1/oauth/workos/mobile/callback",
            "/api/v1/oauth/workos/desktop/callback",
        ],
    )
    def test_sign_in_reaches_its_route_without_the_bypass_user(self, monkeypatch, path) -> None:
        from app.config.settings import settings

        monkeypatch.setattr(settings, "ENV", "development")
        monkeypatch.setattr(settings, "DEV_AUTH_BYPASS_EMAIL", "dev@example.com")
        app = _build_test_app()

        @app.get(path)
        async def sign_in(request: Request) -> dict[str, bool]:
            return {"authenticated": getattr(request.state, "authenticated", False)}

        with patch(
            "app.api.v1.middleware.auth.resolve_dev_bypass_user",
            new_callable=AsyncMock,
            return_value=("ghost@example.com", None),
        ) as resolve:
            resp = TestClient(app).get(path)

        assert (resp.status_code, resp.json()) == (200, {"authenticated": False})
        assert resolve.await_count == 0


# ---------------------------------------------------------------------------
# AUTH_MODE=local: the self-host session path
# ---------------------------------------------------------------------------


LOCAL_USER = UserDocument.model_validate(
    {"id": "507f1f77bcf86cd799439011", "email": "kid@gaia.dev", "name": "Kid"}
)
LOCAL_PUBLIC_PATHS = (
    "/api/v1/auth/signup",
    "/api/v1/auth/login",
    "/api/v1/setup/status",
    "/api/v1/setup/catalog",
)


@pytest.fixture
def local_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config.settings import settings

    monkeypatch.setattr(settings, "AUTH_MODE", "local")


def _build_local_probe_app() -> FastAPI:
    """Every path reports the request.state the middleware left, "unset" where it set nothing."""
    app = FastAPI()

    @app.api_route("/{path:path}", methods=["GET", "POST"])
    async def probe(request: Request) -> dict[str, object]:
        user = getattr(request.state, "user", "unset")
        return {
            "user": user.email if isinstance(user, AuthenticatedUser) else user,
            "auth_provider": getattr(user, "auth_provider", None),
            "authenticated": getattr(request.state, "authenticated", "unset"),
            "new_session": getattr(request.state, "new_session", "unset"),
            "auth_failure": getattr(request.state, "auth_failure", None),
        }

    app.add_middleware(WorkOSAuthMiddleware)
    return app


@pytest.mark.usefixtures("local_mode")
class TestLocalSessionDispatch:
    @pytest.mark.parametrize("path", LOCAL_PUBLIC_PATHS)
    def test_the_pre_auth_surfaces_are_public_by_exact_path_only(self, path: str) -> None:
        client = TestClient(_build_local_probe_app())

        public = client.get(path).json()
        suffixed = client.get(f"{path}/evil").json()

        assert public["authenticated"] == "unset"
        assert suffixed["authenticated"] is False

    def test_a_prefix_exclusion_covers_its_subpaths(self) -> None:
        resp = TestClient(_build_local_probe_app()).get("/api/v1/dev/seed")

        assert resp.json()["authenticated"] == "unset"

    def test_no_session_leaves_an_anonymous_request(self) -> None:
        resp = TestClient(_build_local_probe_app()).get("/api/v1/protected")

        assert resp.json() == {
            "user": None,
            "auth_provider": None,
            "authenticated": False,
            "new_session": None,
            "auth_failure": None,
        }

    @pytest.mark.parametrize("carrier", ["cookie", "bearer"])
    def test_a_session_token_authenticates_as_an_email_account(self, carrier: str) -> None:
        resolve = AsyncMock(return_value=LOCAL_USER.id)
        with (
            patch("app.utils.local_auth_utils.resolve_session_token", resolve),
            patch(
                "app.api.v1.middleware.auth.user_repository.get",
                AsyncMock(return_value=LOCAL_USER),
            ),
        ):
            client = TestClient(_build_local_probe_app())
            if carrier == "cookie":
                client.cookies.set("gaia_session", "session jwt")
                resp = client.get("/api/v1/protected")
            else:
                # Verbatim after the first space, the same as the WorkOS path.
                resp = client.get(
                    "/api/v1/protected", headers={"Authorization": "Bearer session jwt"}
                )

        resolve.assert_awaited_once_with("session jwt")
        assert (resp.json()["user"], resp.json()["auth_provider"]) == ("kid@gaia.dev", "email")

    def test_a_bearer_session_is_taken_verbatim_after_the_first_space(self) -> None:
        resolve = AsyncMock(return_value=None)
        with patch("app.utils.local_auth_utils.resolve_session_token", resolve):
            TestClient(_build_local_probe_app()).get(
                "/api/v1/protected", headers={"Authorization": "Bearer  session.jwt"}
            )

        resolve.assert_awaited_once_with(" session.jwt")

    def test_a_non_bearer_authorization_header_is_not_a_session(self) -> None:
        resolve = AsyncMock(return_value=LOCAL_USER.id)
        with patch("app.utils.local_auth_utils.resolve_session_token", resolve):
            resp = TestClient(_build_local_probe_app()).get(
                "/api/v1/protected", headers={"Authorization": "Basic session.jwt"}
            )

        resolve.assert_not_awaited()
        assert resp.json()["authenticated"] is False

    def test_a_rejected_token_is_flagged_for_the_route_layer(self) -> None:
        with patch(
            "app.utils.local_auth_utils.resolve_session_token", AsyncMock(return_value=None)
        ):
            client = TestClient(_build_local_probe_app())
            client.cookies.set("gaia_session", "stale.jwt")
            resp = client.get("/api/v1/protected")

        assert resp.json()["auth_failure"] == "invalid_or_expired_session"

    def test_a_token_naming_no_account_is_flagged_for_the_route_layer(self) -> None:
        with (
            patch(
                "app.utils.local_auth_utils.resolve_session_token",
                AsyncMock(return_value=LOCAL_USER.id),
            ),
            patch("app.api.v1.middleware.auth.user_repository.get", AsyncMock(return_value=None)),
        ):
            client = TestClient(_build_local_probe_app())
            client.cookies.set("gaia_session", "ghost.jwt")
            resp = client.get("/api/v1/protected")

        assert resp.json()["auth_failure"] == "unknown_local_session_user"

    @pytest.mark.parametrize(
        ("resolve", "lookup", "error"),
        [
            (
                AsyncMock(side_effect=RuntimeError("secret store down")),
                AsyncMock(return_value=LOCAL_USER),
                {
                    "msg": f"{LogTag.API} local session verification error",
                    "auth_failure": "RuntimeError",
                    "error": "secret store down",
                },
            ),
            (
                AsyncMock(return_value=LOCAL_USER.id),
                AsyncMock(side_effect=ConnectionError("database down")),
                {
                    "msg": f"{LogTag.API} local session account lookup error",
                    "error_type": "ConnectionError",
                    "error": "database down",
                },
            ),
        ],
        ids=["secret-store-down", "account-lookup-down"],
    )
    async def test_an_outage_is_an_error_that_neither_authenticates_nor_rejects(
        self, resolve: AsyncMock, lookup: AsyncMock, error: dict[str, str]
    ) -> None:
        with (
            patch("app.utils.local_auth_utils.resolve_session_token", resolve),
            patch("app.api.v1.middleware.auth.user_repository.get", lookup),
        ):
            async with captured_wide_event() as event:
                async with AsyncClient(
                    transport=ASGITransport(app=_build_local_probe_app()), base_url="http://t"
                ) as client:
                    client.cookies.set(LOCAL_SESSION_COOKIE, "session.jwt")
                    client.cookies.set(SESSION_HINT_COOKIE, "1")
                    resp = await client.get("/api/v1/protected")

        assert (resp.json()["authenticated"], resp.json()["auth_failure"]) == (False, None)
        assert resp.headers.get_list("set-cookie") == []
        assert event["errors"] == [error]

    @pytest.mark.regression
    async def test_an_account_route_answers_an_unchecked_session_with_a_retryable_503(self) -> None:
        """A client signs the user out on a 401, so an outage must not produce one."""
        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/api/v1/account")
        async def account(user: Annotated[AuthenticatedUser, Depends(get_account_holder)]) -> str:
            return user.user_id

        app.add_middleware(WorkOSAuthMiddleware)

        with patch(
            "app.utils.local_auth_utils.resolve_session_token",
            AsyncMock(side_effect=ConnectionError("database down")),
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
                client.cookies.set(LOCAL_SESSION_COOKIE, "session.jwt")
                unchecked = await client.get("/api/v1/account")
                client.cookies.clear()
                signed_out = await client.get("/api/v1/account")

        assert unchecked.status_code == 503
        assert {
            "code": "session_check_unavailable",
            "message": "Your session could not be checked right now",
            "fix": "Try again in a moment",
        }.items() <= unchecked.json().items()
        assert signed_out.status_code == 401

    def test_a_token_naming_a_malformed_id_is_an_unknown_user(self) -> None:
        with (
            patch(
                "app.utils.local_auth_utils.resolve_session_token",
                AsyncMock(return_value="not-an-object-id"),
            ),
            patch("app.api.v1.middleware.auth.user_repository.get", new=users_get),
        ):
            client = TestClient(_build_local_probe_app())
            client.cookies.set(LOCAL_SESSION_COOKIE, "session.jwt")
            resp = client.get("/api/v1/protected")

        assert resp.json()["auth_failure"] == "unknown_local_session_user"

    @pytest.mark.usefixtures("_hosted_urls")
    def test_a_local_session_from_before_the_hint_gets_one_for_its_lifetime(self) -> None:
        with (
            patch(
                "app.utils.local_auth_utils.resolve_session_token",
                AsyncMock(return_value=LOCAL_USER.id),
            ),
            patch(
                "app.api.v1.middleware.auth.user_repository.get",
                AsyncMock(return_value=LOCAL_USER),
            ),
        ):
            client = TestClient(_build_local_probe_app())
            client.cookies.set(LOCAL_SESSION_COOKIE, "session.jwt")
            resp = client.get("/api/v1/protected")

        assert resp.headers.get_list("set-cookie") == [
            session_hint_set_cookie(SESSION_TTL_SECONDS, secure=False, domain=".heygaia.io")
        ]

    def test_an_agent_token_authenticates_as_an_email_account(self) -> None:
        with (
            patch(
                "app.api.v1.middleware.auth.verify_agent_token",
                return_value=AgentTokenInfo(user_id=LOCAL_USER.id),
            ),
            patch(
                "app.api.v1.middleware.auth.user_repository.get",
                AsyncMock(return_value=LOCAL_USER),
            ),
        ):
            resp = TestClient(_build_local_probe_app()).post(
                "/api/v1/conversations/conv-1/messages",
                headers={"Authorization": "Bearer agent.jwt"},
            )

        assert (resp.json()["user"], resp.json()["auth_provider"]) == ("kid@gaia.dev", "email")


class TestWorkOSClientChoice:
    def test_an_injected_client_is_the_one_used(self) -> None:
        injected = MagicMock()

        assert WorkOSAuthMiddleware(app=MagicMock(), workos_client=injected).workos is injected

    def test_workos_mode_builds_the_shared_client(self) -> None:
        with patch("app.api.v1.middleware.auth.get_async_workos_client") as build:
            middleware = WorkOSAuthMiddleware(app=MagicMock())

        assert middleware.workos is build.return_value

    def test_local_mode_builds_no_workos_client(self, local_mode: None) -> None:
        with patch("app.api.v1.middleware.auth.get_async_workos_client") as build:
            middleware = WorkOSAuthMiddleware(app=MagicMock())

        assert middleware.workos is None
        build.assert_not_called()


class TestAuthStepTiming:
    async def test_session_authentication_is_timed_as_the_turns_auth_step(self) -> None:
        request = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/v1/chat-stream",
                "query_string": b"",
                "headers": [(b"cookie", b"wos_session=tok")],
                "state": {},
            }
        )
        timings = begin_turn_timings()
        with (
            patch.object(WorkOSAuthMiddleware, "_authenticate_wos_session", new_callable=AsyncMock),
            patch.object(WorkOSAuthMiddleware, "_authenticate_agent_token", new_callable=AsyncMock),
            patch.object(WorkOSAuthMiddleware, "_publish_user"),
        ):
            await _middleware().dispatch(request, AsyncMock(return_value=Response()))

        assert list(timings.steps) == [(TurnPhase.INGRESS, TurnStep.AUTH)]
