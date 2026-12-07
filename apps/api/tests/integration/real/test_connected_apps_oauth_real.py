"""An outside app connects to a user's GAIA end to end on the real app, Postgres, Redis and Mongo.

Only WorkOS is a double: a wos_session cookie whose value is a user id signs that user in. The
/mcp route is a stub added to the test app; the real MCP mount is the tool track's.
"""

import base64
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
import hashlib
import http.server
import json
import secrets
import threading
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy import select

from app.api.v1.middleware.auth import (
    PostHogRequestContextMiddleware,
    WorkOSAuthMiddleware,
    get_current_user,
)
from app.api.v1.middleware.entitlement import EntitlementMiddleware
from app.api.v1.middleware.logging import LoggingMiddleware
from app.api.v1.middleware.unhandled_exception import UnhandledExceptionMiddleware
from app.config.settings import settings
from app.constants.cache import SUBSCRIPTION_PLAN_CACHE_PREFIX
from app.constants.connected_apps import CONNECTED_APP_REFRESH_RETRY_PREFIX
from app.db.postgresql import get_db_session
from app.db.repositories.users import user_repository
from app.models.connected_app import (
    ConnectedAppClient,
    ConnectedAppGrant,
    ConnectedAppGrantStatus,
    ConnectedAppRegistration,
    ConnectedAppRevokeReason,
)
from app.models.user_models import AuthenticatedUser
from app.services.connected_apps import clients, grants
from app.services.connected_apps.access import ConnectedAppPrincipal
from app.services.refresh_credential import hash_refresh_token
from app.utils.auth_utils import build_user_context
from tests.helpers import pick_free_port

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("pg_engine", "real_redis", "mongo_db"),
]

REDIRECT = "http://127.0.0.1:33418/callback"
SCOPES = "gaia:read gaia:write"


@pytest.fixture(autouse=True)
def captured() -> Iterator[MagicMock]:
    with patch.object(grants, "capture") as capture:
        yield capture


async def _session_user(
    session_token: str, workos_client: object
) -> tuple[AuthenticatedUser | None, None]:
    """Stand in for WorkOS: the cookie's value is the user id it signs in."""
    user = await user_repository.get(session_token)
    return (None if user is None else build_user_context(user, auth_provider="workos")), None


def _middleware(app: FastAPI) -> None:
    """Stack the production layers this journey crosses, in production order (innermost first)."""
    app.add_middleware(EntitlementMiddleware)
    app.add_middleware(UnhandledExceptionMiddleware)
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)
    app.add_middleware(PostHogRequestContextMiddleware)
    app.add_middleware(WorkOSAuthMiddleware, workos_client=MagicMock())
    app.add_middleware(LoggingMiddleware)


@pytest.fixture
async def api() -> AsyncIterator[httpx.AsyncClient]:
    with (
        patch("app.core.app_factory.configure_middleware", _middleware),
        patch("app.core.app_factory.lifespan", _noop_lifespan),
        patch("app.api.v1.middleware.auth.authenticate_workos_session", _session_user),
    ):
        from app.core.app_factory import create_app

        app = create_app()

        @app.post("/mcp")
        async def mcp_stub(request: Request) -> dict[str, object]:
            user = get_current_user(request)
            principal: ConnectedAppPrincipal | None = getattr(request.state, "connected_app", None)
            assert user is not None and principal is not None
            return {
                "user_id": user.user_id,
                "auth_provider": user.auth_provider,
                "grant_id": principal.grant_id,
                "scopes": sorted(scope.value for scope in principal.scopes),
            }

        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url=settings.HOST) as client:
            yield client


async def _noop_lifespan(app: FastAPI) -> AsyncIterator[None]:
    yield


@pytest.fixture
async def pro_user(
    make_user: Callable[[], Awaitable[str]], make_pro_subscription: Callable[[str], Awaitable[None]]
) -> str:
    user_id = await make_user()
    await make_pro_subscription(user_id)
    return user_id


def _signed_in(user_id: str) -> dict[str, str]:
    return {"Cookie": f"wos_session={user_id}"}


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _query(url: str) -> dict[str, str]:
    return {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()}


async def _register(api: httpx.AsyncClient) -> str:
    response = await api.post(
        "/register",
        json={
            "redirect_uris": [REDIRECT],
            "client_name": "Cursor",
            "token_endpoint_auth_method": "none",
        },
    )
    assert response.status_code == 201, response.text
    client_id: str = response.json()["client_id"]
    return client_id


async def _consent_request(
    api: httpx.AsyncClient, client_id: str, user_id: str, challenge: str, scope: str | None = SCOPES
) -> str:
    params = {
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "xyz",
        "resource": f"{settings.HOST}/mcp",
    }
    if scope is not None:
        params["scope"] = scope
    response = await api.get("/authorize", params=params, headers=_signed_in(user_id))
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    assert location.startswith(f"{settings.FRONTEND_URL}/connected-apps/consent?request=")
    return _query(location)["request"]


async def _approve(api: httpx.AsyncClient, request_id: str, user_id: str, access: str) -> str:
    response = await api.post(
        "/api/v1/connected-apps/approve",
        json={"request_id": request_id, "access": access},
        headers=_signed_in(user_id),
    )
    assert response.status_code == 200, response.text
    redirect = _query(response.json()["redirect_url"])
    assert redirect["state"] == "xyz"
    return redirect["code"]


async def _exchange(
    api: httpx.AsyncClient, client_id: str, code: str, verifier: str
) -> dict[str, str]:
    response = await api.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "client_id": client_id,
            "code_verifier": verifier,
            "resource": f"{settings.HOST}/mcp",
        },
    )
    assert response.status_code == 200, response.text
    tokens: dict[str, str] = response.json()
    return tokens


async def _refresh(api: httpx.AsyncClient, client_id: str, refresh_token: str) -> httpx.Response:
    return await api.post(
        "/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": client_id,
        },
    )


async def _connect(
    api: httpx.AsyncClient, client_id: str, user_id: str, access: str = "read_write"
) -> dict[str, str]:
    verifier, challenge = _pkce()
    request_id = await _consent_request(api, client_id, user_id, challenge)
    code = await _approve(api, request_id, user_id, access)
    return await _exchange(api, client_id, code, verifier)


async def _mcp(api: httpx.AsyncClient, access_token: str) -> httpx.Response:
    return await api.post("/mcp", headers={"Authorization": f"Bearer {access_token}"})


async def _grant_row(grant_id: str) -> ConnectedAppGrant:
    async with get_db_session() as session:
        return (
            await session.execute(select(ConnectedAppGrant).where(ConnectedAppGrant.id == grant_id))
        ).scalar_one()


class TestDynamicRegistrationJourney:
    async def test_register_authorize_consent_exchange_call_refresh_replay_and_disconnect(
        self, api: httpx.AsyncClient, pro_user: str, real_redis: Redis
    ) -> None:
        client_id = await _register(api)
        verifier, challenge = _pkce()
        request_id = await _consent_request(api, client_id, pro_user, challenge)

        prompt = await api.get(
            f"/api/v1/connected-apps/consent/{request_id}", headers=_signed_in(pro_user)
        )
        assert prompt.status_code == 200, prompt.text
        shown = prompt.json()
        assert [level["access"] for level in shown.pop("access_levels")] == ["read", "read_write"]
        assert shown == {
            "app": {
                "name": "Cursor",
                "identity_host": "127.0.0.1",
                "verified": False,
                "logo_uri": None,
                "redirect_host": "127.0.0.1",
            },
            "offered": "read_write",
            "current_access": None,
            "requires_upgrade": False,
        }
        assert (await grants.live_grant_for_app(pro_user, client_id)) is None

        code = await _approve(api, request_id, pro_user, "read_write")
        tokens = await _exchange(api, client_id, code, verifier)
        assert tokens["token_type"] == "Bearer"
        assert tokens["scope"] == SCOPES
        assert tokens["expires_in"] == 3600

        called = await _mcp(api, tokens["access_token"])
        assert called.status_code == 200, called.text
        grant = await grants.live_grant_for_app(pro_user, client_id)
        assert grant is not None
        assert called.json() == {
            "user_id": pro_user,
            "auth_provider": "connected_app",
            "grant_id": grant.id,
            "scopes": ["gaia:read", "gaia:write"],
        }

        refreshed = await _refresh(api, client_id, tokens["refresh_token"])
        assert refreshed.status_code == 200, refreshed.text
        renewed = refreshed.json()
        assert renewed["refresh_token"] != tokens["refresh_token"]
        assert (await _mcp(api, renewed["access_token"])).status_code == 200

        retry_key = (
            f"{CONNECTED_APP_REFRESH_RETRY_PREFIX}{hash_refresh_token(tokens['refresh_token'])}"
        )
        assert await real_redis.delete(retry_key) == 1
        replayed = await _refresh(api, client_id, tokens["refresh_token"])
        assert replayed.status_code == 400
        assert replayed.json()["error"] == "invalid_grant"
        row = await _grant_row(grant.id)
        assert row.status == ConnectedAppGrantStatus.REVOKED
        assert row.revoke_reason == ConnectedAppRevokeReason.REFRESH_REUSE
        cut_off = await _mcp(api, renewed["access_token"])
        assert cut_off.status_code == 401
        assert cut_off.headers["WWW-Authenticate"] == (
            f'Bearer resource_metadata="{settings.HOST}/.well-known/oauth-protected-resource/mcp", '
            'error="invalid_token"'
        )

        reconnected = await _connect(api, client_id, pro_user)
        listed = await api.get("/api/v1/connected-apps/grants", headers=_signed_in(pro_user))
        assert listed.status_code == 200
        (app,) = listed.json()["apps"]
        assert app["app"]["name"] == "Cursor"
        assert app["access"] == "read_write"
        disconnected = await api.delete(
            f"/api/v1/connected-apps/grants/{app['grant_id']}", headers=_signed_in(pro_user)
        )
        assert disconnected.status_code == 204
        assert (await _mcp(api, reconnected["access_token"])).status_code == 401
        assert (await _refresh(api, client_id, reconnected["refresh_token"])).status_code == 400

    async def test_a_user_who_is_not_on_pro_meets_the_paywall_on_mcp_and_on_approve(
        self, api: httpx.AsyncClient, pro_user: str, real_redis: Redis
    ) -> None:
        client_id = await _register(api)
        tokens = await _connect(api, client_id, pro_user)
        assert (await _mcp(api, tokens["access_token"])).status_code == 200

        await real_redis.delete(f"{SUBSCRIPTION_PLAN_CACHE_PREFIX}{pro_user}")

        gated = await _mcp(api, tokens["access_token"])
        assert gated.status_code == 402
        assert gated.json()["code"] == "subscription_required"
        _, challenge = _pkce()
        request_id = await _consent_request(api, client_id, pro_user, challenge)
        prompt = await api.get(
            f"/api/v1/connected-apps/consent/{request_id}", headers=_signed_in(pro_user)
        )
        assert prompt.status_code == 200 and prompt.json()["requires_upgrade"] is True
        approve = await api.post(
            "/api/v1/connected-apps/approve",
            json={"request_id": request_id, "access": "read"},
            headers=_signed_in(pro_user),
        )
        assert approve.status_code == 402
        declined = await api.post(
            f"/api/v1/connected-apps/consent/{request_id}/decline",
            headers=_signed_in(pro_user),
        )
        assert declined.status_code == 200
        assert _query(declined.json()["redirect_url"]) == {"error": "access_denied", "state": "xyz"}

    async def test_narrowing_in_settings_lands_on_the_apps_next_request(
        self, api: httpx.AsyncClient, pro_user: str
    ) -> None:
        client_id = await _register(api)
        tokens = await _connect(api, client_id, pro_user)
        grant = await grants.live_grant_for_app(pro_user, client_id)
        assert grant is not None

        narrowed = await api.patch(
            f"/api/v1/connected-apps/grants/{grant.id}",
            json={"access": "read"},
            headers=_signed_in(pro_user),
        )

        assert narrowed.status_code == 200 and narrowed.json()["access"] == "read"
        called = await _mcp(api, tokens["access_token"])
        assert called.status_code == 200 and called.json()["scopes"] == ["gaia:read"]

    async def test_two_devices_keep_their_own_access_and_their_own_sign_out(
        self, api: httpx.AsyncClient, pro_user: str
    ) -> None:
        client_id = await _register(api)
        laptop = await _connect(api, client_id, pro_user, "read_write")
        phone = await _connect(api, client_id, pro_user, "read")

        refreshed = await _refresh(api, client_id, laptop["refresh_token"])
        assert refreshed.status_code == 200, refreshed.text
        laptop = refreshed.json()
        assert (await _mcp(api, laptop["access_token"])).json()["scopes"] == [
            "gaia:read",
            "gaia:write",
        ]
        assert (await _mcp(api, phone["access_token"])).json()["scopes"] == ["gaia:read"]

        revoked = await api.post(
            "/revoke",
            data={
                "token": phone["refresh_token"],
                "token_type_hint": "refresh_token",
                "client_id": client_id,
            },
        )
        assert revoked.status_code == 200
        assert (await _mcp(api, phone["access_token"])).status_code == 401
        assert (await _mcp(api, laptop["access_token"])).status_code == 200
        grant = await grants.live_grant_for_app(pro_user, client_id)
        assert grant is not None

        disconnected = await api.delete(
            f"/api/v1/connected-apps/grants/{grant.id}", headers=_signed_in(pro_user)
        )
        assert disconnected.status_code == 204
        assert (await _mcp(api, laptop["access_token"])).status_code == 401
        assert (await _refresh(api, client_id, laptop["refresh_token"])).status_code == 400

    async def test_a_wrong_verifier_burns_the_code(
        self, api: httpx.AsyncClient, pro_user: str
    ) -> None:
        client_id = await _register(api)
        verifier, challenge = _pkce()
        request_id = await _consent_request(api, client_id, pro_user, challenge)
        code = await _approve(api, request_id, pro_user, "read")

        wrong = await api.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": REDIRECT,
                "client_id": client_id,
                "code_verifier": "not-the-verifier",
            },
        )
        right = await api.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": REDIRECT,
                "client_id": client_id,
                "code_verifier": verifier,
            },
        )

        assert wrong.status_code == 400 and wrong.json()["error"] == "invalid_grant"
        assert right.status_code == 400 and right.json()["error"] == "invalid_grant"
        assert await grants.live_grant_for_app(pro_user, client_id) is None


class _DocumentHandler(http.server.BaseHTTPRequestHandler):
    document: bytes = b""

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(self.document)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the base class's name
        return None


class _PlainHttpToLocalhost(httpx.AsyncBaseTransport):
    """Carry the https client_id the spec requires to the plain-http server this test runs."""

    def __init__(self) -> None:
        self._inner = httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        request.url = request.url.copy_with(scheme="http")
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


@pytest.fixture
def document_url() -> Iterator[str]:
    """Serve a client metadata document from a real local socket at an https client_id."""
    port = pick_free_port()
    client_id = f"https://127.0.0.1:{port}/oauth-client.json"
    _DocumentHandler.document = json.dumps(
        {
            "client_id": client_id,
            "client_name": "Claude",
            "redirect_uris": [REDIRECT],
            "logo_uri": "https://claude.ai/logo.png",
            "token_endpoint_auth_method": "none",
        }
    ).encode()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), _DocumentHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    with patch.object(
        clients, "mcp_http_client", lambda: httpx.AsyncClient(transport=_PlainHttpToLocalhost())
    ):
        yield client_id
    server.shutdown()
    server.server_close()


class TestClientMetadataDocumentJourney:
    async def test_an_app_known_by_its_document_connects_without_registering(
        self, api: httpx.AsyncClient, pro_user: str, document_url: str
    ) -> None:
        verifier, challenge = _pkce()
        request_id = await _consent_request(api, document_url, pro_user, challenge, scope=None)

        prompt = await api.get(
            f"/api/v1/connected-apps/consent/{request_id}", headers=_signed_in(pro_user)
        )
        assert prompt.status_code == 200, prompt.text
        assert prompt.json()["app"] == {
            "name": "Claude",
            "identity_host": "127.0.0.1",
            "verified": True,
            "logo_uri": "https://claude.ai/logo.png",
            "redirect_host": "127.0.0.1",
        }
        assert prompt.json()["offered"] == "read_write"

        code = await _approve(api, request_id, pro_user, "read_write")
        tokens = await _exchange(api, document_url, code, verifier)
        called = await _mcp(api, tokens["access_token"])

        assert called.status_code == 200, called.text
        assert called.json()["scopes"] == ["gaia:read", "gaia:write"]
        async with get_db_session() as session:
            stored = await session.get(ConnectedAppClient, document_url)
        assert stored is not None
        assert stored.registration is ConnectedAppRegistration.CIMD
        assert stored.client_secret_hash is None
        assert stored.client_metadata.token_endpoint_auth_method == "none"
