"""Drive the connected-app MCP server with the real MCP client, signed in as an injected app."""

from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager, contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import AnyHttpUrl
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.api.mcp_server import mount_mcp_server, running_mcp_sessions
from app.api.v1.endpoints.sandbox_execute import (
    SandboxExecuteRequest,
    SandboxExecuteResponse,
    sandbox_execute,
)
from app.api.v1.middleware.auth import (
    SANDBOX_CALLBACK_PATHS,
    PostHogRequestContextMiddleware,
    request_analytics_context,
)
from app.config.connected_apps import AuthorizationServerAddresses
from app.config.settings import settings
from app.models.user_models import AuthenticatedUser
from app.services.connected_apps.access import ConnectedAppPrincipal
from shared.py.analytics.context import analytics_context

#: The origin the connected-app MCP server answers on in a unit test.
MCP_TEST_ORIGIN = "https://api.gaia.test"


def mcp_test_app(principal: ConnectedAppPrincipal) -> FastAPI:
    """Mount the real MCP server behind a stand-in for the auth middleware's /mcp sign-in and its real attribution."""
    app = FastAPI()

    class _SignIn(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
            request.state.connected_app = principal
            request.state.user = AuthenticatedUser(user_id=principal.user_id)
            return await call_next(request)

    app.add_middleware(PostHogRequestContextMiddleware)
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
async def mcp_client_session(principal: ConnectedAppPrincipal) -> AsyncGenerator[ClientSession]:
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


def _sandbox_callback() -> Request:
    """Build a sandbox script's callback as the API receives it: its own request on the execute route."""
    return Request(
        {
            "type": "http",
            "method": "POST",
            "scheme": "https",
            "server": ("api.gaia.test", 443),
            "path": SANDBOX_CALLBACK_PATHS[0],
            "query_string": b"",
            "headers": [],
        }
    )


@contextmanager
def sandbox_scripting(*calls: dict[str, object]) -> Generator[list[SandboxExecuteResponse]]:
    """Run each script in a stand-in sandbox whose gaia client sends calls to the real execute route.

    Each call is the client's request body, sent with the token the script was started with and
    attributed as the auth middleware attributes a callback. Yields the route's answers.
    """
    answers: list[SandboxExecuteResponse] = []

    async def run(script: str, *, envs: dict[str, str], **_: object) -> SimpleNamespace:
        del script
        for call in calls:
            with analytics_context(request_analytics_context(_sandbox_callback())):
                answers.append(
                    await sandbox_execute(
                        SandboxExecuteRequest.model_validate(call),
                        authorization=f"Bearer {envs['GAIA_EXECUTE_TOKEN']}",
                    )
                )
        return SimpleNamespace(exit_code=0, stdout="", stderr="")

    sandbox = SimpleNamespace(
        sandbox_id="sbx-test", commands=SimpleNamespace(run=run), files=AsyncMock()
    )

    @asynccontextmanager
    async def acquire(user_id: str, *, lifetime_seconds: int) -> AsyncGenerator[SimpleNamespace]:
        del user_id, lifetime_seconds
        yield sandbox

    script_run = "app.services.sandbox.script_run"
    with (
        patch.object(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", "s" * 32),
        patch.object(settings, "SANDBOX_EXECUTE_CALLBACK_URL", "https://api.test/sandbox/execute"),
        patch(f"{script_run}.acquire_ephemeral_sandbox", acquire),
        patch(f"{script_run}.is_code_mode_enabled", AsyncMock(return_value=True)),
    ):
        yield answers
