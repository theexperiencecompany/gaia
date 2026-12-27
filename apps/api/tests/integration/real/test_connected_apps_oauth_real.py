"""An outside app connects to a user's GAIA end to end on the real app, Postgres, Redis and Mongo.

Only WorkOS is a double: a wos_session cookie whose value is a user id signs that user in. The
/mcp resource is the real mount, with its MCP sessions running as the app's lifespan runs them.
"""

import asyncio
import base64
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
import hashlib
import http.server
import json
import secrets
import threading
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import httpx
from langgraph.store.base import SearchItem, SearchOp
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import TextContent
import pytest
from redis.asyncio import Redis

from app.agents.tools.core import retrieval
from app.api.mcp_server import running_mcp_sessions
from app.api.v1.middleware.auth import PostHogRequestContextMiddleware, WorkOSAuthMiddleware
from app.api.v1.middleware.entitlement import EntitlementMiddleware
from app.api.v1.middleware.logging import LoggingMiddleware
from app.api.v1.middleware.unhandled_exception import UnhandledExceptionMiddleware
from app.config.settings import settings
from app.constants.cache import SUBSCRIPTION_PLAN_CACHE_PREFIX
from app.constants.connected_apps import CONNECTED_APP_REFRESH_RETRY_PREFIX
from app.db.repositories.connected_app_clients import connected_app_client_repository
from app.db.repositories.connected_app_grants import connected_app_grant_repository
from app.db.repositories.users import user_repository
from app.models.connected_app_models import (
    ConnectedAppGrantDocument,
    ConnectedAppGrantStatus,
    ConnectedAppRegistration,
    ConnectedAppRevokeReason,
)
from app.models.user_models import AuthenticatedUser
from app.services.connected_apps import access, clients, grants
from app.services.hil.preferences import set_tool_override
from app.services.refresh_credential import hash_refresh_token
from app.utils.auth_utils import build_user_context
from tests.helpers import pick_free_port, search_store

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("pg_engine", "real_redis", "real_tool_registry"),
]

REDIRECT = "http://127.0.0.1:33418/callback"
TODO_TITLE = "Buy milk"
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
async def transport() -> AsyncIterator[httpx.ASGITransport]:
    """Serve the real app, its OAuth routes and its /mcp mount, with the MCP sessions running."""
    with (
        patch("app.core.app_factory.configure_middleware", _middleware),
        patch("app.core.app_factory.lifespan", _noop_lifespan),
        patch("app.api.v1.middleware.auth.authenticate_workos_session", _session_user),
    ):
        from app.core.app_factory import create_app

        app = create_app()
        stop = asyncio.Event()
        running = asyncio.Event()

        async def serve_sessions() -> None:
            # One task owns the session manager's task group from entry to exit, as a lifespan does.
            async with running_mcp_sessions(app):
                running.set()
                await stop.wait()

        sessions = asyncio.create_task(serve_sessions())
        await running.wait()
        try:
            yield httpx.ASGITransport(app=app, raise_app_exceptions=False)
        finally:
            stop.set()
            await sessions


@pytest.fixture
async def api(transport: httpx.ASGITransport) -> AsyncIterator[httpx.AsyncClient]:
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
    """List the tools with one bare JSON-RPC request, for the HTTP answer the auth layers give."""
    return await api.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json, text/event-stream",
        },
    )


async def _scopes(access_token: str) -> list[str]:
    """Return the scopes /mcp resolves an access token to on each request."""
    caller = await access.resolve_access(access_token)
    assert caller is not None
    return sorted(scope.value for scope in caller.principal.scopes)


@asynccontextmanager
async def _mcp_session(
    transport: httpx.ASGITransport, access_token: str
) -> AsyncGenerator[ClientSession]:
    """Connect the real MCP client to /mcp as the app the access token belongs to."""
    async with (
        httpx.AsyncClient(
            transport=transport,
            base_url=settings.HOST,
            headers={"Authorization": f"Bearer {access_token}"},
        ) as http,
        streamable_http_client(f"{settings.HOST}/mcp", http_client=http) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        yield session


async def _listed_titles(session: ClientSession) -> list[str]:
    """Return the titles list_tasks shows the app, read through /mcp as the app reads them."""
    listed = await session.call_tool("execute", {"tool_name": "list_tasks", "data": {}})
    assert not listed.isError, listed.content
    [block] = listed.content
    assert isinstance(block, TextContent)
    return [task["title"] for task in json.loads(block.text)["tasks"]]


async def _grant_row(grant_id: str) -> ConnectedAppGrantDocument:
    grant = await connected_app_grant_repository.get_any(grant_id)
    assert grant is not None
    return grant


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
        self, api: httpx.AsyncClient, transport: httpx.ASGITransport, pro_user: str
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
        async with _mcp_session(transport, tokens["access_token"]) as session:
            refused = await session.call_tool(
                "execute",
                {
                    "tool_name": "create_tasks",
                    "data": {"tasks": [{"title": TODO_TITLE, "who": "user"}]},
                },
            )
            listed = await _listed_titles(session)
        assert refused.isError
        assert refused.structuredContent is not None
        assert refused.structuredContent["error"] == "read_only"
        assert TODO_TITLE not in listed

    async def test_two_devices_keep_their_own_access_and_their_own_sign_out(
        self, api: httpx.AsyncClient, pro_user: str
    ) -> None:
        client_id = await _register(api)
        laptop = await _connect(api, client_id, pro_user, "read_write")
        phone = await _connect(api, client_id, pro_user, "read")

        refreshed = await _refresh(api, client_id, laptop["refresh_token"])
        assert refreshed.status_code == 200, refreshed.text
        laptop = refreshed.json()
        assert await _scopes(laptop["access_token"]) == ["gaia:read", "gaia:write"]
        assert await _scopes(phone["access_token"]) == ["gaia:read"]
        assert (await _mcp(api, laptop["access_token"])).status_code == 200
        assert (await _mcp(api, phone["access_token"])).status_code == 200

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


def _catalog_answer(op: SearchOp) -> list[SearchItem]:
    """Rank list_tasks first in the general space, as the real index does for "list my tasks"."""
    now = datetime.now(UTC)
    hits = {"general": [("list_tasks", 0.9), ("create_tasks", 0.6)]}.get(op.namespace_prefix[0], [])
    return [
        SearchItem(
            namespace=op.namespace_prefix,
            key=key,
            value={},
            created_at=now,
            updated_at=now,
            score=score,
        )
        for key, score in hits
    ]


class TestTheMcpResource:
    """An outside app's model finds, reads and runs the user's tools through the real /mcp mount."""

    async def test_a_read_grant_finds_reads_and_runs_a_read_tool_and_is_refused_a_write(
        self, api: httpx.AsyncClient, transport: httpx.ASGITransport, pro_user: str
    ) -> None:
        tokens = await _connect(api, await _register(api), pro_user, access="read")

        # The one double: the catalog's vector index, which needs an embeddings provider.
        index = search_store(_catalog_answer)
        with patch.object(retrieval, "get_catalog_store", AsyncMock(return_value=index)):
            async with _mcp_session(transport, tokens["access_token"]) as session:
                tools = await session.list_tools()
                found = await session.call_tool("search_tools", {"query": "list my tasks"})
                schema = await session.call_tool("get_tool_schema", {"tool_name": "list_tasks"})
                refused = await session.call_tool(
                    "execute",
                    {
                        "tool_name": "create_tasks",
                        "data": {"tasks": [{"title": TODO_TITLE, "who": "user"}]},
                    },
                )
                listed = await _listed_titles(session)

        assert sorted(tool.name for tool in tools.tools) == [
            "ask_gaia",
            "ask_gaia_status",
            "execute",
            "get_tool_schema",
            "run_code",
            "search_tools",
        ]
        assert not found.isError, found.content
        assert found.structuredContent is not None
        assert "list_tasks" in [tool["name"] for tool in found.structuredContent["tools"]]
        assert not schema.isError, schema.content
        assert schema.structuredContent is not None
        assert schema.structuredContent["tool_name"] == "list_tasks"
        assert refused.isError
        assert refused.structuredContent is not None
        assert refused.structuredContent["error"] == "read_only"
        assert TODO_TITLE not in listed

    async def test_a_write_grant_runs_a_write_tool_as_its_user(
        self, api: httpx.AsyncClient, transport: httpx.ASGITransport, pro_user: str
    ) -> None:
        tokens = await _connect(api, await _register(api), pro_user, access="read_write")

        async with _mcp_session(transport, tokens["access_token"]) as session:
            wrote = await session.call_tool(
                "execute",
                {
                    "tool_name": "create_tasks",
                    "data": {"tasks": [{"title": TODO_TITLE, "who": "user"}]},
                    "idempotency_key": "create-milk",
                },
            )
            listed = await _listed_titles(session)

        assert not wrote.isError, wrote.content
        assert TODO_TITLE in listed

    @pytest.mark.usefixtures("conversation_runtime")
    async def test_a_write_the_user_asks_about_waits_on_them_in_gaia_and_runs_nothing(
        self, api: httpx.AsyncClient, transport: httpx.ASGITransport, pro_user: str
    ) -> None:
        tokens = await _connect(api, await _register(api), pro_user, access="read_write")
        await set_tool_override(pro_user, "create_tasks", True)

        with (
            patch("app.services.hil.bridge.notify_approval_pending", AsyncMock()) as pushed,
            patch("app.services.hil.bridge.capture"),
            patch("app.services.hil.preferences.capture"),
        ):
            async with _mcp_session(transport, tokens["access_token"]) as session:
                asked = await session.call_tool(
                    "execute",
                    {
                        "tool_name": "create_tasks",
                        "data": {"tasks": [{"title": TODO_TITLE, "who": "user"}]},
                    },
                )
                listed = await _listed_titles(session)

        assert asked.isError
        assert asked.structuredContent is not None
        assert asked.structuredContent["error"] == "approval_pending"
        link = asked.structuredContent["approval"]["url"]
        [block] = asked.content
        assert isinstance(block, TextContent) and link in block.text
        assert TODO_TITLE not in listed
        pushed.assert_awaited_once()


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
        clients,
        "endpoint_http_client",
        lambda *, allow_private: httpx.AsyncClient(transport=_PlainHttpToLocalhost()),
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
        stored = await connected_app_client_repository.get(document_url)
        assert stored is not None
        assert stored.registration is ConnectedAppRegistration.CIMD
        assert stored.client_secret_hash is None
        assert stored.client_metadata.token_endpoint_auth_method == "none"
