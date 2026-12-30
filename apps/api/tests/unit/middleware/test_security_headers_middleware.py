"""Every response carries the browser protections, and none breaks a page the app frames."""

from unittest.mock import patch

from fastapi import FastAPI, Request, WebSocket
import pytest
from starlette.responses import HTMLResponse, Response
from starlette.testclient import TestClient

from app.api.v1.middleware.security_headers import SecurityHeadersMiddleware
from app.config.origins import get_allowed_origins
from app.config.settings import settings
from app.core.middleware import configure_middleware

pytestmark = pytest.mark.unit


def _app() -> FastAPI:
    app = FastAPI()

    @app.get("/page")
    async def page() -> HTMLResponse:
        return HTMLResponse("<p>hi</p>")

    @app.get("/shared-page")
    async def shared_page() -> HTMLResponse:
        return HTMLResponse(
            "<p>hi</p>",
            headers={"Content-Security-Policy": "sandbox; frame-ancestors https://heygaia.io"},
        )

    @app.get("/strict-page")
    async def strict_page() -> HTMLResponse:
        return HTMLResponse("<p>hi</p>", headers={"Content-Security-Policy": "sandbox"})

    @app.get("/pdf")
    async def pdf() -> Response:
        return Response(b"%PDF", media_type="application/pdf")

    @app.get("/own")
    async def own() -> HTMLResponse:
        return HTMLResponse(
            "<p>hi</p>",
            headers={
                "X-Frame-Options": "SAMEORIGIN",
                "Strict-Transport-Security": "max-age=1",
                "X-Content-Type-Options": "own",
            },
        )

    @app.get("/varies")
    async def varies() -> Response:
        return Response(headers={"Vary": "Accept-Encoding"})

    @app.get("/names-it")
    async def names_it() -> Response:
        return Response(headers={"Vary": "origin"})

    @app.get("/bare")
    async def bare() -> Response:
        return Response(status_code=204)

    @app.post("/echo")
    async def echo(request: Request) -> Response:
        return Response(await request.body())

    @app.websocket("/ws")
    async def ws(socket: WebSocket) -> None:
        await socket.accept()
        await socket.send_text("hello")
        await socket.close()

    return app


@pytest.fixture
def client() -> TestClient:
    app = _app()
    app.add_middleware(SecurityHeadersMiddleware)
    return TestClient(app)


@pytest.mark.parametrize(
    ("path", "framing"),
    [
        ("/page", "DENY"),
        ("/strict-page", "DENY"),
        ("/shared-page", None),
        ("/pdf", None),
        ("/bare", None),
    ],
)
def test_only_html_that_names_no_framer_refuses_a_frame(
    client: TestClient, path: str, framing: str | None
) -> None:
    response = client.get(path)

    assert response.headers.get("x-frame-options") == framing
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    ("environment", "expected"), [("production", "max-age=31536000"), ("development", None)]
)
def test_https_is_pinned_only_where_it_is_the_only_scheme(
    client: TestClient, environment: str, expected: str | None
) -> None:
    with patch.object(settings, "ENV", environment):
        response = client.get("/pdf")

    assert response.headers.get("strict-transport-security") == expected


def test_a_header_the_route_set_is_kept(client: TestClient) -> None:
    with patch.object(settings, "ENV", "production"):
        headers = client.get("/own").headers

    assert headers.get_list("x-frame-options") == ["SAMEORIGIN"]
    assert headers.get_list("strict-transport-security") == ["max-age=1"]
    assert headers.get_list("x-content-type-options") == ["own"]


def test_the_request_body_reaches_the_route(client: TestClient) -> None:
    assert client.post("/echo", content=b"sent").content == b"sent"


def test_a_websocket_passes_through(client: TestClient) -> None:
    with client.websocket_connect("/ws") as socket:
        assert socket.receive_text() == "hello"


def test_a_preflight_answered_by_cors_carries_the_headers() -> None:
    app = _app()
    configure_middleware(app)

    response = TestClient(app).options(
        "/page",
        headers={"Origin": get_allowed_origins()[0], "Access-Control-Request-Method": "GET"},
    )

    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    ("path", "vary"),
    [("/pdf", "Origin"), ("/varies", "Accept-Encoding, Origin"), ("/names-it", "origin")],
)
def test_every_answer_is_cached_apart_from_one_asked_by_an_origin(
    client: TestClient, path: str, vary: str
) -> None:
    """A brief's picture kept from a plain request was then refused to the page reading its pixels."""
    assert client.get(path).headers["vary"] == vary
