"""An outside app's run_code script calls back through /sandbox/execute under the app's live grant."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.tools.execute.dispatch import ToolExecutionResult
from app.api.v1.endpoints.sandbox_execute import (
    SandboxExecuteRequest,
    SandboxToolSchemaRequest,
    sandbox_execute,
    sandbox_tool_schema,
)
from app.models.connected_app import ConnectedAppScope
from app.models.execute_models import AllowedEffect, ConnectedApp, DispatchErrorKind
from app.services.connected_apps import grants
from app.services.sandbox import execute_token
from app.services.sandbox.execute_token import AppRun, ExecuteGrant, mint_execute_token
from app.utils.errors import AppError
from tests.unit.services.connected_apps.conftest import client_row

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("no_stored_home_timezone", "fake_redis")]

ROUTE = "app.api.v1.endpoints.sandbox_execute"
CLIENT = "claude-desktop"
SECRET = "unit-test-secret-0123456789abcdef0123456789abcdef"
SEND = SandboxExecuteRequest(tool_name="GMAIL_SEND_EMAIL", data={"to": "a@example.com"})


@pytest.fixture(autouse=True)
async def registered_app(sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions() as session:
        session.add(client_row(CLIENT, client_name="Claude"))
        await session.commit()


@pytest.fixture(autouse=True)
def _secret_and_no_capture() -> Iterator[None]:
    with (
        patch.object(execute_token.settings, "SANDBOX_EXECUTE_TOKEN_SECRET", SECRET),
        patch.object(grants, "capture"),
    ):
        yield


async def _write_grant(user_id: str) -> str:
    scopes = [ConnectedAppScope.READ, ConnectedAppScope.WRITE]
    return (await grants.authorize_grant(user_id, CLIENT, scopes, "dcr")).grant_id


def _app_bearer(user_id: str, grant_id: str) -> str:
    token = mint_execute_token(
        ExecuteGrant(
            user_id=user_id,
            run_id="run-1",
            scoped_tool_names=None,
            effect=None,
            app=AppRun(grant_id=grant_id),
        ),
        ttl_seconds=60,
    )
    return f"Bearer {token}"


def _sent() -> AsyncMock:
    return AsyncMock(return_value=ToolExecutionResult(ok=True, resolved_name="GMAIL_SEND_EMAIL"))


class TestRevokedMidScript:
    async def test_the_next_call_runs_nothing_and_tells_the_script_why(self, user_id: str) -> None:
        grant_id = await _write_grant(user_id)
        bearer = _app_bearer(user_id, grant_id)
        await grants.revoke_grant(user_id, grant_id)

        with patch(f"{ROUTE}.dispatch_tool", new=_sent()) as dispatch:
            response = await sandbox_execute(SEND, authorization=bearer)

        dispatch.assert_not_awaited()
        assert response.ok is False
        assert response.error is not None
        assert response.error.kind is DispatchErrorKind.APP_DISCONNECTED

    async def test_its_schema_lookups_are_refused_too(self, user_id: str) -> None:
        grant_id = await _write_grant(user_id)
        bearer = _app_bearer(user_id, grant_id)
        await grants.revoke_grant(user_id, grant_id)

        with pytest.raises(AppError) as err:
            await sandbox_tool_schema(
                SandboxToolSchemaRequest(tool_name="GMAIL_SEND_EMAIL"), authorization=bearer
            )

        assert err.value.status_code == 403


class TestNarrowedMidScript:
    async def test_the_next_call_runs_read_only(self, user_id: str) -> None:
        grant_id = await _write_grant(user_id)
        bearer = _app_bearer(user_id, grant_id)
        await grants.narrow_to_read(user_id, grant_id)

        with patch(f"{ROUTE}.dispatch_tool", new=_sent()) as dispatch:
            await sandbox_execute(SEND, authorization=bearer)

        assert dispatch.await_args.kwargs["space"].effect is AllowedEffect.READ_ONLY

    async def test_a_live_grant_runs_in_the_apps_space_under_its_name(self, user_id: str) -> None:
        grant_id = await _write_grant(user_id)

        with patch(f"{ROUTE}.dispatch_tool", new=_sent()) as dispatch:
            await sandbox_execute(SEND, authorization=_app_bearer(user_id, grant_id))

        space = dispatch.await_args.kwargs["space"]
        assert space.effect is AllowedEffect.READ_WRITE
        assert space.app == ConnectedApp(grant_id=grant_id, name="Claude")
