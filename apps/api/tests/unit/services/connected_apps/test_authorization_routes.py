"""The real OAuth routes end to end on SQLite and fakeredis: registration secrets and per-device credentials."""

import base64
from collections.abc import AsyncIterator, Iterator
import hashlib
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from httpx import ASGITransport, AsyncClient, BasicAuth, Response
from pydantic import AnyHttpUrl
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.applications import Starlette

from app.api.authorization_server import authorization_server_routes
from app.config.connected_apps import AuthorizationServerAddresses
from app.constants.connected_apps import CONSENT_REQUEST_PARAM
from app.db.repositories.users import user_repository
from app.models.connected_app_models import (
    ConnectedAppAccess,
    ConnectedAppGrantDocument,
    ConnectedAppRevokeReason,
)
from app.services.connected_apps import access, consent, grants
from tests.helpers import users_get
from tests.refresh_credential_fakes import RotationRetryCache

pytestmark = pytest.mark.unit

ISSUER = "https://api.example"
ADDRESSES = AuthorizationServerAddresses(
    issuer=AnyHttpUrl(ISSUER),
    resource=AnyHttpUrl(f"{ISSUER}/mcp"),
    resource_metadata=AnyHttpUrl(f"{ISSUER}/.well-known/oauth-protected-resource/mcp"),
    consent_page="https://app.example/connected-apps/consent",
)
REDIRECT = "https://app.example/callback"
VERIFIER = "v" * 43
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
)


@pytest.fixture(autouse=True)
def stores(sessions: async_sessionmaker[AsyncSession], cache: RotationRetryCache) -> None:
    """Keep the store but not the skewed clock: the library checks a code's expiry against the real time."""


@pytest.fixture(autouse=True)
def users() -> Iterator[None]:
    with patch.object(user_repository, "get", AsyncMock(side_effect=users_get)):
        yield


@pytest.fixture(autouse=True)
def captured() -> Iterator[MagicMock]:
    with patch.object(grants, "capture") as capture:
        yield capture


@pytest.fixture
async def server(fake_redis: object) -> AsyncIterator[AsyncClient]:
    app = Starlette(routes=authorization_server_routes(ADDRESSES))
    async with AsyncClient(transport=ASGITransport(app=app), base_url=ISSUER) as http:
        yield http


async def _register(server: AsyncClient, auth_method: str) -> dict[str, str]:
    response = await server.post(
        "/register",
        json={"redirect_uris": [REDIRECT], "token_endpoint_auth_method": auth_method},
    )
    assert response.status_code == 201
    registered: dict[str, str] = response.json()
    return registered


async def _code(
    server: AsyncClient, client_id: str, user_id: str, access_level: ConnectedAppAccess
) -> str:
    authorize = await server.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": REDIRECT,
            "code_challenge": CHALLENGE,
            "code_challenge_method": "S256",
            "state": "s",
        },
    )
    assert authorize.status_code == 302
    request_id = parse_qs(urlsplit(authorize.headers["location"]).query)[CONSENT_REQUEST_PARAM][0]
    redirect = await consent.approve(request_id, user_id, access_level)
    return parse_qs(urlsplit(redirect).query)["code"][0]


async def _connect_device(
    server: AsyncClient,
    client_id: str,
    user_id: str,
    access_level: ConnectedAppAccess,
    secret: str | None = None,
) -> dict[str, str]:
    form = {
        "grant_type": "authorization_code",
        "code": await _code(server, client_id, user_id, access_level),
        "redirect_uri": REDIRECT,
        "client_id": client_id,
        "code_verifier": VERIFIER,
    } | ({} if secret is None else {"client_secret": secret})
    response = await server.post("/token", data=form)
    assert response.status_code == 200, response.text
    tokens: dict[str, str] = response.json()
    return tokens


async def _refresh(
    server: AsyncClient, client_id: str, refresh_token: str, scope: str | None = None
) -> Response:
    form = {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client_id}
    return await server.post("/token", data=form | ({} if scope is None else {"scope": scope}))


async def _revoke(server: AsyncClient, client_id: str, refresh_token: str) -> None:
    response = await server.post(
        "/revoke",
        data={"token": refresh_token, "token_type_hint": "refresh_token", "client_id": client_id},
    )
    assert response.status_code == 200


async def _can_write(tokens: dict[str, str]) -> bool | None:
    caller = await access.resolve_access(tokens["access_token"])
    return None if caller is None else ConnectedAppAccess.of(caller.principal.scopes).can_write


async def _revoke_reason(
    sessions: async_sessionmaker[AsyncSession], user_id: str
) -> ConnectedAppRevokeReason | None:
    async with sessions() as session:
        row = (
            await session.execute(
                text("SELECT id FROM connected_app_grants WHERE user_id = :user"), {"user": user_id}
            )
        ).scalar_one()
        grant = await session.get(ConnectedAppGrantDocument, row)
    assert grant is not None
    return grant.revoke_reason


class TestRegisteredSecrets:
    async def test_a_registered_secret_is_returned_once_and_never_stored(
        self, server: AsyncClient, sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        registered = await _register(server, "client_secret_post")
        secret = registered["client_secret"]

        async with sessions() as session:
            stored = (
                await session.execute(
                    text("SELECT * FROM connected_app_clients WHERE client_id = :id"),
                    {"id": registered["client_id"]},
                )
            ).one()

        assert secret
        assert all(secret not in str(value) for value in stored)

    async def test_the_token_endpoint_takes_the_right_secret_and_refuses_a_wrong_or_missing_one(
        self, server: AsyncClient, user_id: str
    ) -> None:
        registered = await _register(server, "client_secret_post")
        client_id, secret = registered["client_id"], registered["client_secret"]

        for presented in ("wrong", None):
            form = {
                "grant_type": "authorization_code",
                "code": await _code(server, client_id, user_id, ConnectedAppAccess.READ),
                "redirect_uri": REDIRECT,
                "client_id": client_id,
                "code_verifier": VERIFIER,
            } | ({} if presented is None else {"client_secret": presented})
            refused = await server.post("/token", data=form)
            assert refused.status_code == 401
            assert refused.json()["error"] == "unauthorized_client"

        tokens = await _connect_device(server, client_id, user_id, ConnectedAppAccess.READ, secret)
        assert await _can_write(tokens) is False

    async def test_a_secret_sent_as_http_basic_is_accepted(
        self, server: AsyncClient, user_id: str
    ) -> None:
        registered = await _register(server, "client_secret_basic")
        client_id = registered["client_id"]

        response = await server.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": await _code(server, client_id, user_id, ConnectedAppAccess.READ_WRITE),
                "redirect_uri": REDIRECT,
                "client_id": client_id,
                "code_verifier": VERIFIER,
            },
            auth=BasicAuth(client_id, registered["client_secret"]),
        )

        assert response.status_code == 200
        assert await _can_write(response.json()) is True

    async def test_a_wrong_basic_secret_is_unauthorized(
        self, server: AsyncClient, user_id: str
    ) -> None:
        client_id = (await _register(server, "client_secret_basic"))["client_id"]

        response = await server.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": await _code(server, client_id, user_id, ConnectedAppAccess.READ),
                "redirect_uri": REDIRECT,
                "client_id": client_id,
                "code_verifier": VERIFIER,
            },
            auth=BasicAuth(client_id, "wrong"),
        )

        assert response.status_code == 401
        assert response.json()["error"] == "unauthorized_client"

    async def test_a_public_client_needs_no_secret(self, server: AsyncClient, user_id: str) -> None:
        registered = await _register(server, "none")

        assert "client_secret" not in registered
        tokens = await _connect_device(
            server, registered["client_id"], user_id, ConnectedAppAccess.READ
        )
        assert await _can_write(tokens) is False

    async def test_revocation_authenticates_the_secret_the_same_way(
        self, server: AsyncClient, user_id: str
    ) -> None:
        registered = await _register(server, "client_secret_post")
        client_id, secret = registered["client_id"], registered["client_secret"]
        tokens = await _connect_device(server, client_id, user_id, ConnectedAppAccess.READ, secret)
        form = {"token": tokens["access_token"], "client_id": client_id}

        refused = await server.post("/revoke", data=form | {"client_secret": "wrong"})
        assert refused.status_code == 401
        assert refused.json()["error"] == "unauthorized_client"
        assert await _can_write(tokens) is False

        assert (
            await server.post("/revoke", data=form | {"client_secret": secret})
        ).status_code == 200
        assert await _can_write(tokens) is None


class TestTwoDevices:
    async def test_each_device_keeps_its_own_access_and_its_own_revocation(
        self, server: AsyncClient, user_id: str, sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        client_id = (await _register(server, "none"))["client_id"]
        laptop = await _connect_device(server, client_id, user_id, ConnectedAppAccess.READ_WRITE)
        phone = await _connect_device(server, client_id, user_id, ConnectedAppAccess.READ)

        refreshed = await _refresh(server, client_id, laptop["refresh_token"])
        assert refreshed.status_code == 200
        laptop = refreshed.json()
        assert laptop["scope"] == "gaia:read gaia:write"
        assert await _can_write(laptop) is True
        widened = await _refresh(server, client_id, phone["refresh_token"], "gaia:write")
        assert (widened.status_code, widened.json()["error"]) == (400, "invalid_scope")
        assert await _can_write(phone) is False

        await _revoke(server, client_id, phone["refresh_token"])

        assert await _can_write(phone) is None
        assert (await _refresh(server, client_id, phone["refresh_token"])).status_code == 400
        refreshed = await _refresh(server, client_id, laptop["refresh_token"])
        assert refreshed.status_code == 200
        laptop = refreshed.json()
        assert await _can_write(laptop) is True

        await _revoke(server, client_id, laptop["refresh_token"])

        assert await _can_write(laptop) is None
        assert await _revoke_reason(sessions, user_id) == ConnectedAppRevokeReason.CLIENT

    @pytest.mark.parametrize("replaying", ["laptop", "phone"])
    async def test_a_replay_on_either_device_signs_out_both(
        self,
        server: AsyncClient,
        user_id: str,
        cache: RotationRetryCache,
        sessions: async_sessionmaker[AsyncSession],
        replaying: str,
    ) -> None:
        client_id = (await _register(server, "none"))["client_id"]
        devices = {
            "laptop": await _connect_device(
                server, client_id, user_id, ConnectedAppAccess.READ_WRITE
            ),
            "phone": await _connect_device(server, client_id, user_id, ConnectedAppAccess.READ),
        }
        stolen = devices[replaying]["refresh_token"]
        devices[replaying] = (await _refresh(server, client_id, stolen)).json()
        cache.store.clear()

        replay = await _refresh(server, client_id, stolen)

        assert (replay.status_code, replay.json()["error"]) == (400, "invalid_grant")
        for tokens in devices.values():
            assert await _can_write(tokens) is None
            assert (await _refresh(server, client_id, tokens["refresh_token"])).status_code == 400
        assert await _revoke_reason(sessions, user_id) == ConnectedAppRevokeReason.REFRESH_REUSE
