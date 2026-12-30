"""MAINTENANCE_MODE answers every request from the outside of the stack, before auth and any database."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, WebSocket
import pytest
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response
from starlette.testclient import TestClient
from starlette.types import Message, Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect

from app.api.v1.middleware import maintenance
from app.api.v1.middleware.maintenance import (
    MAINTENANCE_MESSAGE,
    WEBSOCKET_TRY_AGAIN_LATER,
    MaintenanceMiddleware,
)
from app.config.origins import get_allowed_origins
from app.config.settings import settings
from app.constants.error_codes import MAINTENANCE
from app.core.middleware import configure_middleware
from tests.factories import make_authenticated_user

pytestmark = pytest.mark.unit

ALLOWED_ORIGIN = get_allowed_origins()[0]


@pytest.fixture
def engine_getter() -> Iterator[AsyncMock]:
    with patch("app.db.postgresql.get_postgresql_engine", new_callable=AsyncMock) as getter:
        getter.side_effect = AssertionError("maintenance mode touched Postgres")
        yield getter


async def _pass_through(request: Request, call_next: RequestResponseEndpoint) -> Response:
    return await call_next(request)


@pytest.fixture
def auth_dispatch() -> Iterator[list[AsyncMock]]:
    with (
        patch(
            "app.api.v1.middleware.auth.WorkOSAuthMiddleware.dispatch",
            new_callable=AsyncMock,
            side_effect=_pass_through,
        ) as workos,
        patch(
            "app.core.bot_auth_middleware.BotAuthMiddleware.dispatch",
            new_callable=AsyncMock,
            side_effect=_pass_through,
        ) as bot,
    ):
        yield [workos, bot]


@pytest.fixture
def client(engine_getter: AsyncMock, auth_dispatch: list[AsyncMock]) -> TestClient:
    app = FastAPI()

    @app.get("/api/v1/things")
    async def things() -> dict[str, bool]:
        return {"ok": True}

    @app.websocket("/api/v1/ws/chat")
    async def chat(websocket: WebSocket) -> None:
        await websocket.accept()
        await websocket.close()

    configure_middleware(app)
    return TestClient(app)


@pytest.fixture
def maintenance_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "MAINTENANCE_MODE", True)


@pytest.mark.usefixtures("maintenance_on")
def test_a_route_is_the_503_envelope_with_a_retry_hint(client: TestClient) -> None:
    response = client.get("/api/v1/things")

    assert response.status_code == 503
    assert response.headers["retry-after"] == "300"
    assert response.json() == {"message": MAINTENANCE_MESSAGE, "code": MAINTENANCE}


@pytest.mark.usefixtures("maintenance_on")
def test_the_liveness_probe_stays_up(client: TestClient) -> None:
    assert client.get("/health").status_code == 200


@pytest.mark.usefixtures("maintenance_on")
def test_no_auth_or_database_is_touched(
    client: TestClient, engine_getter: AsyncMock, auth_dispatch: list[AsyncMock]
) -> None:
    client.get("/api/v1/things", headers={"Cookie": "wos-session=abc", "X-Bot-API-Key": "k"})

    engine_getter.assert_not_called()
    for dispatch in auth_dispatch:
        dispatch.assert_not_called()


@pytest.mark.usefixtures("maintenance_on")
def test_a_signed_in_probe_records_no_activity(
    client: TestClient, auth_dispatch: list[AsyncMock]
) -> None:
    """Regression for #2226: a probe carrying a session cookie wrote users.last_active_at mid-cutover."""

    async def sign_in(request: Request, call_next: RequestResponseEndpoint) -> Response:
        request.state.user = make_authenticated_user()
        return await call_next(request)

    auth_dispatch[0].side_effect = sign_in
    with patch(
        "app.api.v1.middleware.activity.mark_user_seen", new_callable=AsyncMock
    ) as mark_user_seen:
        response = client.get("/health", headers={"Cookie": "wos-session=abc"})

    assert response.status_code == 200
    mark_user_seen.assert_not_awaited()
    for dispatch in auth_dispatch:
        dispatch.assert_not_called()


@pytest.mark.usefixtures("maintenance_on")
def test_a_websocket_is_closed_with_try_again_later(client: TestClient) -> None:
    with (
        client.websocket_connect("/api/v1/ws/chat") as ws,
        pytest.raises(WebSocketDisconnect) as closed,
    ):
        ws.receive_json()

    assert closed.value.code == 1013


@pytest.mark.usefixtures("maintenance_on")
def test_the_503_carries_cors_headers_so_a_browser_can_read_it(client: TestClient) -> None:
    response = client.get("/api/v1/things", headers={"Origin": ALLOWED_ORIGIN})

    assert response.status_code == 503
    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN


def test_when_off_a_request_reaches_the_routes(
    client: TestClient, auth_dispatch: list[AsyncMock]
) -> None:
    response = client.get("/api/v1/things")

    assert response.status_code == 200
    assert response.json() == {"ok": True}


async def test_a_websocket_is_accepted_then_closed_with_try_again_later(
    maintenance_on: None,
) -> None:
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "websocket.connect"}

    async def send(message: Message) -> None:
        sent.append(message)

    async def downstream(*_: object) -> None:
        raise AssertionError("maintenance mode let the websocket through")

    scope: Scope = {"type": "websocket", "path": "/api/v1/ws/chat", "headers": []}
    await MaintenanceMiddleware(downstream, probe_app=downstream)(scope, receive, send)

    assert sent == [
        {"type": "websocket.accept"},
        {"type": "websocket.close", "code": WEBSOCKET_TRY_AGAIN_LATER},
    ]


async def test_the_503_is_sent_with_the_callers_receive_channel(
    maintenance_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    handed: list[tuple[Receive, Send]] = []

    async def response(scope: Scope, receive: Receive, send: Send) -> None:
        handed.append((receive, send))

    async def receive() -> Message:
        return {"type": "http.request"}

    async def send(_: Message) -> None:
        return None

    async def downstream(*_: object) -> None:
        raise AssertionError("maintenance mode let the request through")

    monkeypatch.setattr(maintenance, "error_response", lambda *_, **__: response)
    scope: Scope = {"type": "http", "method": "POST", "path": "/api/v1/things", "headers": []}
    await MaintenanceMiddleware(downstream, probe_app=downstream)(scope, receive, send)

    assert handed == [(receive, send)]


async def test_a_probe_is_handed_to_the_probe_app_with_the_callers_receive_and_send(
    maintenance_on: None,
) -> None:
    handed: list[tuple[Receive, Send]] = []

    async def probe_app(scope: Scope, receive: Receive, send: Send) -> None:
        handed.append((receive, send))

    async def downstream(*_: object) -> None:
        raise AssertionError("maintenance mode ran a probe through the user middlewares")

    async def receive() -> Message:
        return {"type": "http.request"}

    async def send(_: Message) -> None:
        return None

    scope: Scope = {"type": "http", "method": "GET", "path": "/health", "headers": []}
    await MaintenanceMiddleware(downstream, probe_app=probe_app)(scope, receive, send)

    assert handed == [(receive, send)]


async def test_when_off_the_app_is_handed_the_callers_receive_and_send() -> None:
    handed: list[tuple[Receive, Send]] = []

    async def downstream(scope: Scope, receive: Receive, send: Send) -> None:
        handed.append((receive, send))

    async def receive() -> Message:
        return {"type": "http.request"}

    async def send(_: Message) -> None:
        return None

    async def probe_app(*_: object) -> None:
        raise AssertionError("with maintenance off a request went around the middlewares")

    scope: Scope = {"type": "http", "method": "GET", "path": "/api/v1/things", "headers": []}
    await MaintenanceMiddleware(downstream, probe_app=probe_app)(scope, receive, send)

    assert handed == [(receive, send)]


PREFLIGHT_HEADERS = {
    "Origin": ALLOWED_ORIGIN,
    "Access-Control-Request-Method": "PATCH",
    "Access-Control-Request-Headers": "x-custom-header",
}


def test_cors_preflight_allows_credentials_every_method_and_any_header(
    client: TestClient,
) -> None:
    response = client.options("/api/v1/things", headers=PREFLIGHT_HEADERS)

    assert response.status_code == 200
    assert response.headers["access-control-allow-credentials"] == "true"
    assert set(response.headers["access-control-allow-methods"].split(", ")) == {
        "GET",
        "POST",
        "PUT",
        "DELETE",
        "PATCH",
        "OPTIONS",
    }
    assert response.headers["access-control-allow-headers"] == "x-custom-header"


def test_cors_trusts_any_localhost_port_under_the_development_policy(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "ENV", "development")
    origin = "http://worktree.localhost:4123"

    response = client.options("/api/v1/things", headers={**PREFLIGHT_HEADERS, "Origin": origin})

    assert response.headers["access-control-allow-origin"] == origin


@pytest.fixture
def remote_frontend(monkeypatch: pytest.MonkeyPatch) -> str:
    """Set a frontend origin the localhost regex does not cover, before the app is built."""
    origin = "https://app.example.com"
    monkeypatch.setattr(settings, "FRONTEND_URL", origin)
    return origin


def test_cors_trusts_the_configured_frontend_origin(
    remote_frontend: str, client: TestClient
) -> None:
    response = client.options(
        "/api/v1/things", headers={**PREFLIGHT_HEADERS, "Origin": remote_frontend}
    )

    assert response.headers["access-control-allow-origin"] == remote_frontend


async def test_in_maintenance_the_lifespan_still_reaches_the_app(maintenance_on: None) -> None:
    handed: list[tuple[Scope, Receive, Send]] = []

    async def downstream(scope: Scope, receive: Receive, send: Send) -> None:
        handed.append((scope, receive, send))

    async def probe_app(*_: object) -> None:
        raise AssertionError("the lifespan was handed to the probe app")

    async def receive() -> Message:
        return {"type": "lifespan.startup"}

    async def send(_: Message) -> None:
        return None

    scope: Scope = {"type": "lifespan"}
    await MaintenanceMiddleware(downstream, probe_app=probe_app)(scope, receive, send)

    assert handed == [(scope, receive, send)]
