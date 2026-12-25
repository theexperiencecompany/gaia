"""The /mcp branch of the auth middleware: a connected app's bearer, and nothing else, signs it in."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.api.v1.middleware import auth
from app.api.v1.middleware.auth import WorkOSAuthMiddleware, get_current_user
from app.config.settings import settings
from app.constants.connected_apps import CONNECTED_APP_AUTH_PROVIDER
from app.core.request_context import get_authenticated_user
from app.models.connected_app_models import ConnectedAppScope
from app.models.user_models import AccountDeletionState, UserDocument
from app.services.connected_apps.access import ConnectedAppCaller, ConnectedAppPrincipal

pytestmark = pytest.mark.unit

USER_ID = "507f1f77bcf86cd799439011"
PRM_URL = f"{settings.HOST}/.well-known/oauth-protected-resource/mcp"
CALLER = ConnectedAppCaller(
    principal=ConnectedAppPrincipal(
        grant_id="grant-1",
        user_id=USER_ID,
        client_id="7b4f2d3e-1a2b-4c5d-8e9f-0a1b2c3d4e5f",
        scopes=frozenset({ConnectedAppScope.READ}),
    ),
    user=UserDocument.model_validate({"id": USER_ID, "email": "owner@example.com"}),
)


@pytest.fixture(autouse=True)
def _no_dev_bypass(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "DEV_AUTH_BYPASS_EMAIL", None)


@pytest.fixture
def resolve() -> Iterator[AsyncMock]:
    with patch.object(auth, "resolve_access", AsyncMock(return_value=None)) as resolve_access:
        yield resolve_access


def _app() -> FastAPI:
    app = FastAPI()

    @app.api_route("/mcp", methods=["GET", "POST", "OPTIONS"])
    @app.get("/mcp/tools")
    @app.get("/api/v1/mcp/servers")
    @app.get("/api/v1/protected")
    async def whoami(request: Request) -> dict[str, object]:
        user = get_current_user(request)
        principal: ConnectedAppPrincipal | None = getattr(request.state, "connected_app", None)
        return {
            "user_id": user.user_id if user else None,
            "auth_provider": user.auth_provider if user else None,
            "grant_id": principal.grant_id if principal else None,
            "scopes": sorted(principal.scopes) if principal else None,
            "context_user": (context.user_id if (context := get_authenticated_user()) else None),
        }

    app.add_middleware(WorkOSAuthMiddleware, workos_client=MagicMock())
    return app


def _client() -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=_app(), raise_app_exceptions=False), base_url="http://test"
    )


class TestChallenge:
    async def test_no_bearer_is_a_challenge_that_names_the_resource_metadata(
        self, resolve: AsyncMock
    ) -> None:
        async with _client() as client:
            response = await client.post("/mcp")

        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == f'Bearer resource_metadata="{PRM_URL}"'
        assert response.json()["code"] == "NOT_AUTHENTICATED"
        resolve.assert_not_awaited()

    @pytest.mark.parametrize("path", ["/mcp", "/mcp/tools"])
    async def test_a_token_that_resolves_to_nobody_is_an_invalid_token(
        self, resolve: AsyncMock, path: str
    ) -> None:
        async with _client() as client:
            response = await client.get(path, headers={"Authorization": "Bearer stale"})

        assert response.status_code == 401
        assert (
            response.headers["WWW-Authenticate"]
            == f'Bearer resource_metadata="{PRM_URL}", error="invalid_token"'
        )
        resolve.assert_awaited_once_with("stale")

    async def test_a_store_failure_is_a_server_error_never_an_invalid_token(
        self, resolve: AsyncMock
    ) -> None:
        resolve.side_effect = RedisConnectionError("down")

        async with _client() as client:
            response = await client.get("/mcp", headers={"Authorization": "Bearer live"})

        assert response.status_code == 500

    async def test_a_preflight_carries_no_credentials_and_passes(self, resolve: AsyncMock) -> None:
        async with _client() as client:
            response = await client.options("/mcp")

        assert response.status_code == 200
        assert response.json()["user_id"] is None
        resolve.assert_not_awaited()

    async def test_where_no_authorization_server_runs_the_branch_lets_the_404_through(
        self, resolve: AsyncMock
    ) -> None:
        with patch.object(auth, "authorization_server_addresses", return_value=None):
            async with _client() as client:
                response = await client.post("/mcp", headers={"Authorization": "Bearer live"})

        assert response.status_code == 200
        assert response.json()["user_id"] is None
        resolve.assert_not_awaited()


class TestSignedIn:
    async def test_an_app_of_an_account_being_deleted_is_refused_and_keeps_its_token(
        self, resolve: AsyncMock
    ) -> None:
        locked = AccountDeletionState(erase_after=datetime(2027, 1, 7, tzinfo=UTC))
        resolve.return_value = replace(
            CALLER, user=CALLER.user.model_copy(update={"deletion": locked})
        )

        async with _client() as client:
            response = await client.post("/mcp", headers={"Authorization": "Bearer live"})

        assert response.status_code == 403
        assert "www-authenticate" not in response.headers
        body = response.json()
        assert (body["message"], body["code"]) == (
            "This account is being deleted",
            "ACCOUNT_BEING_DELETED",
        )

    async def test_a_live_token_runs_the_request_as_the_user_with_the_grant_on_the_request(
        self, resolve: AsyncMock
    ) -> None:
        resolve.return_value = CALLER

        async with _client() as client:
            response = await client.post("/mcp", headers={"Authorization": "Bearer live"})

        assert response.status_code == 200
        assert response.json() == {
            "user_id": USER_ID,
            "auth_provider": CONNECTED_APP_AUTH_PROVIDER,
            "grant_id": "grant-1",
            "scopes": ["gaia:read"],
            "context_user": USER_ID,
        }
        resolve.assert_awaited_once_with("live")

    @pytest.mark.parametrize("scheme", ["bearer", "BEARER"])
    async def test_the_bearer_scheme_is_matched_in_any_case(
        self, resolve: AsyncMock, scheme: str
    ) -> None:
        resolve.return_value = CALLER

        async with _client() as client:
            response = await client.post("/mcp", headers={"Authorization": f"{scheme} live"})

        assert response.status_code == 200
        assert response.json()["grant_id"] == "grant-1"
        resolve.assert_awaited_once_with("live")

    async def test_the_dev_bypass_never_applies_to_mcp(
        self, resolve: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "DEV_AUTH_BYPASS_EMAIL", "dev@example.com")

        async with _client() as client:
            response = await client.post("/mcp")

        assert response.status_code == 401
        assert "resource_metadata" in response.headers["WWW-Authenticate"]


class TestEverywhereElse:
    @pytest.mark.parametrize("path", ["/api/v1/mcp/servers", "/api/v1/protected"])
    async def test_an_mcp_token_is_never_a_session_off_mcp(
        self, resolve: AsyncMock, path: str
    ) -> None:
        resolve.return_value = CALLER
        with patch.object(
            auth, "authenticate_workos_session", AsyncMock(return_value=(None, None))
        ):
            async with _client() as client:
                response = await client.get(path, headers={"Authorization": "Bearer live"})

        assert response.status_code == 200
        assert response.json()["user_id"] is None
        assert response.json()["grant_id"] is None
        resolve.assert_not_awaited()
