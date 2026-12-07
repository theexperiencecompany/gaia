"""MCPTokenStore against a real AsyncSession, which expires its rows on commit like prod's."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from unittest.mock import patch

from cryptography.fernet import Fernet
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.db.tables.oauth import MCPCredential
from app.models.mcp_config import DCRClientRegistration
from app.models.oauth_models import MCPAuthType, MCPCredentialStatus
from app.services.mcp import mcp_token_store
from app.services.mcp.mcp_token_store import MCPTokenStore
from shared.py.wide_events import log


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(MCPCredential.__table__.create)

    @asynccontextmanager
    async def factory() -> AsyncIterator[AsyncSession]:
        async with AsyncSession(engine) as session:
            yield session

    with patch.object(mcp_token_store, "get_db_session", factory):
        yield factory
    await engine.dispose()


@pytest.fixture
def store() -> MCPTokenStore:
    token_store = MCPTokenStore("user-1")
    token_store._cipher = Fernet(Fernet.generate_key())
    return token_store


async def _save(factory, **fields: object) -> None:
    async with factory() as session:
        session.add(
            MCPCredential(
                user_id="user-1",
                integration_id="posthog",
                auth_type=MCPAuthType.OAUTH,
                **fields,
            )
        )
        await session.commit()


@pytest.mark.regression
async def test_a_rejected_grant_is_forgotten_without_raising(session_factory, store) -> None:
    # PostHog, 2026-11-28: invalid_grant reached this, and reading the row after
    # commit raised MissingGreenlet, so the refresh logged an exception instead.
    await _save(
        session_factory,
        status=MCPCredentialStatus.CONNECTED,
        access_token=store._encrypt("access"),
        refresh_token=store._encrypt("refresh"),
        client_registration=DCRClientRegistration(client_id="dcr-client").model_dump_json(),
    )

    with patch.object(log, "info") as info:
        await store.forget_rejected_grant("posthog", "refresh", client_id="dcr-client")

    async with session_factory() as session:
        cred = (await session.execute(select(MCPCredential))).scalar_one()
        assert (cred.access_token, cred.refresh_token, cred.client_registration) == (
            None,
            None,
            None,
        )
    info.assert_called_once_with(
        "[MCP] Forgot rejected OAuth grant", integration_id="posthog", client_forgotten=True
    )


@pytest.mark.regression
async def test_a_rejected_grant_keeps_a_client_registered_under_another_id(
    session_factory, store
) -> None:
    registration = DCRClientRegistration(client_id="dcr-client").model_dump_json()
    await _save(
        session_factory,
        status=MCPCredentialStatus.CONNECTED,
        access_token=store._encrypt("access"),
        refresh_token=store._encrypt("refresh"),
        client_registration=registration,
    )

    with patch.object(log, "info") as info:
        await store.forget_rejected_grant("posthog", "refresh", client_id="other-client")

    async with session_factory() as session:
        cred = (await session.execute(select(MCPCredential))).scalar_one()
        assert (cred.refresh_token, cred.client_registration) == (None, registration)
    info.assert_called_once_with(
        "[MCP] Forgot rejected OAuth grant", integration_id="posthog", client_forgotten=False
    )


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        (None, "never_connected"),
        ({"status": MCPCredentialStatus.ERROR}, "status_error"),
        ({"status": MCPCredentialStatus.CONNECTED}, "grant_rejected"),
        (
            {"status": MCPCredentialStatus.CONNECTED, "access_token": "x"},
            "expired_without_refresh_token",
        ),
        (
            {"status": MCPCredentialStatus.CONNECTED, "access_token": "x", "refresh_token": "y"},
            "refresh_failed",
        ),
    ],
)
async def test_the_unavailable_token_reason_names_the_stored_state(
    session_factory, store, fields: dict[str, object] | None, reason: str
) -> None:
    if fields is not None:
        await _save(session_factory, **fields)

    assert await store.oauth_token_unavailable_reason("posthog") == reason
