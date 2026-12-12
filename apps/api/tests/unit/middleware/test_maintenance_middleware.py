"""MAINTENANCE_MODE answers every request from the outside of the stack, before auth and any database."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, WebSocket
import pytest
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api.v1.middleware.maintenance import MAINTENANCE_MESSAGE
from app.config.settings import settings
from app.constants.error_codes import MAINTENANCE
from app.core.middleware import configure_middleware, get_allowed_origins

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

    @app.get("/health")
    async def health() -> dict[str, bool]:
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
