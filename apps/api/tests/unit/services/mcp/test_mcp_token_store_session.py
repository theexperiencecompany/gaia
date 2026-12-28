"""MCPTokenStore against a real AsyncSession, which expires its rows on commit like prod's."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import postgresql
from app.db.tables.oauth import MCPCredential
from app.models.mcp_config import DCRClientRegistration
from app.models.oauth_models import MCPAuthType, MCPCredentialStatus
from app.services.mcp import mcp_token_store
from app.services.mcp.credential_cipher import CredentialColumn
from app.services.mcp.credential_vault import CredentialVault
from app.services.mcp.mcp_token_store import MCPTokenStore
from shared.py.wide_events import log
from tests.credential_tables import credentials_engine


@pytest.fixture
async def session_factory():
    async with credentials_engine() as engine:

        @asynccontextmanager
        async def factory() -> AsyncGenerator[AsyncSession]:
            async with AsyncSession(engine) as session:
                yield session

        with (
            patch.object(mcp_token_store, "get_db_session", factory),
            patch.object(postgresql, "get_postgresql_engine", AsyncMock(return_value=engine)),
        ):
            yield factory


@pytest.fixture
def store(credential_key: None) -> MCPTokenStore:
    return MCPTokenStore("user-1")


def _sealed(column: CredentialColumn, plaintext: str) -> str:
    return CredentialVault("user-1").seal("posthog", column, plaintext)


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
        access_token=_sealed(CredentialColumn.ACCESS_TOKEN, "access"),
        refresh_token=_sealed(CredentialColumn.REFRESH_TOKEN, "refresh"),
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
        access_token=_sealed(CredentialColumn.ACCESS_TOKEN, "access"),
        refresh_token=_sealed(CredentialColumn.REFRESH_TOKEN, "refresh"),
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


async def _add_grant(factory, integration_id: str, **fields: object) -> None:
    fields.setdefault("status", MCPCredentialStatus.CONNECTED)
    fields.setdefault("auth_type", MCPAuthType.OAUTH)
    fields.setdefault("refresh_token", "refresh")
    async with factory() as session:
        session.add(MCPCredential(user_id="user-1", integration_id=integration_id, **fields))
        await session.commit()


async def test_a_grant_is_due_only_when_its_stored_expiry_is_within_a_day(
    session_factory,
) -> None:
    now = datetime(2026, 12, 10, 12, tzinfo=UTC)
    await _add_grant(session_factory, "expires-soon", token_expires_at=now + timedelta(hours=20))
    await _add_grant(session_factory, "already-expired", token_expires_at=now - timedelta(days=3))
    await _add_grant(
        session_factory, "expires-in-exactly-a-day", token_expires_at=now + timedelta(days=1)
    )
    await _add_grant(session_factory, "expires-later", token_expires_at=now + timedelta(days=3))
    await _add_grant(
        session_factory,
        "no-expiry-idle-for-weeks",
        token_expires_at=None,
        updated_at=now - timedelta(days=30),
    )
    await _add_grant(
        session_factory,
        "no-refresh-token",
        refresh_token=None,
        token_expires_at=now + timedelta(hours=1),
    )
    await _add_grant(
        session_factory,
        "signed-out",
        status=MCPCredentialStatus.ERROR,
        token_expires_at=now + timedelta(hours=1),
    )
    await _add_grant(
        session_factory,
        "bearer",
        auth_type=MCPAuthType.BEARER,
        token_expires_at=now + timedelta(hours=1),
    )

    due = await mcp_token_store.grants_due_for_renewal(now)

    assert [grant.integration_id for grant in due] == ["already-expired", "expires-soon"]
    assert {grant.user_id for grant in due} == {"user-1"}


async def test_deleting_an_integrations_credentials_keeps_every_other_one(session_factory) -> None:
    await _add_grant(session_factory, "moved")
    await _add_grant(session_factory, "untouched")

    await mcp_token_store.delete_every_credential("moved")

    async with session_factory() as session:
        kept = (await session.execute(select(MCPCredential.integration_id))).scalars().all()
    assert kept == ["untouched"]
