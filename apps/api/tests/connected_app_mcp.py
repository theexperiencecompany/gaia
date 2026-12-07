"""Drive the connected-app MCP server with the real MCP client, signed in as an injected app."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import AnyHttpUrl
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.api.mcp_server import mount_mcp_server, running_mcp_sessions
from app.config.connected_apps import AuthorizationServerAddresses
from app.services.connected_apps.access import ConnectedAppPrincipal

#: The origin the connected-app MCP server answers on in a unit test.
MCP_TEST_ORIGIN = "https://api.gaia.test"


def mcp_test_app(principal: ConnectedAppPrincipal) -> FastAPI:
    """Mount the real MCP server behind a stand-in for the auth middleware's /mcp sign-in."""
    app = FastAPI()

    class _SignIn(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
            request.state.connected_app = principal
            return await call_next(request)

    app.add_middleware(_SignIn)
    mount_mcp_server(
        app,
        AuthorizationServerAddresses(
            issuer=AnyHttpUrl(MCP_TEST_ORIGIN),
            resource=AnyHttpUrl(f"{MCP_TEST_ORIGIN}/mcp"),
            resource_metadata=AnyHttpUrl(
                f"{MCP_TEST_ORIGIN}/.well-known/oauth-protected-resource/mcp"
            ),
            consent_page="https://gaia.test/connected-apps/consent",
        ),
    )
    return app


@asynccontextmanager
async def mcp_client_session(principal: ConnectedAppPrincipal) -> AsyncIterator[ClientSession]:
    """Connect the real MCP client to the real server, signed in as principal."""
    app = mcp_test_app(principal)
    async with (
        running_mcp_sessions(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=MCP_TEST_ORIGIN) as http,
        streamable_http_client(f"{MCP_TEST_ORIGIN}/mcp", http_client=http) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        yield session
