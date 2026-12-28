"""A CLI login write-back against real Redis and Postgres: a disconnect is never undone by it.

The grant lock is the only thing that orders the two, so only the real lock and a real row prove it.
"""

import asyncio
from collections.abc import Awaitable, Callable

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.models.connector_credentials import (
    CliLoginCredential,
    ConnectorCredential,
)
from app.services.connectors.credentials import keep_login_current
from app.services.mcp.connector_credential_store import ConnectorCredentialStore
from app.services.mcp.credential_cipher import CredentialPurpose
from app.services.mcp.mcp_token_store import MCPTokenStore

CONNECTOR_ID = "login-cli"
HOSTS = "~/.config/cli/hosts.yml"

pytestmark = pytest.mark.usefixtures("pg_engine", "credential_key", "real_redis")


def _login(token: str) -> CliLoginCredential:
    return CliLoginCredential(files={HOSTS: f"oauth_token: {token}\n".encode()})


async def _rows(engine: AsyncEngine, user_id: str) -> int:
    async with engine.connect() as conn:
        result = await conn.execute(
            text("SELECT count(*) FROM mcp_credentials WHERE user_id = :u"), {"u": user_id}
        )
        return int(result.scalar_one())


async def test_a_disconnect_during_a_write_back_waits_for_it_and_still_forgets_the_login(
    pg_engine: AsyncEngine,
    user_id: str,
    monkeypatch: pytest.MonkeyPatch,
    make_connector_row: Callable[[str, str], Awaitable[None]],
    lock_refused: asyncio.Event,
) -> None:
    await make_connector_row(user_id, CONNECTOR_ID)
    store = ConnectorCredentialStore(user_id)
    used = _login("old")
    await store.store(CONNECTOR_ID, used)
    storing, may_finish = asyncio.Event(), asyncio.Event()
    real_store = ConnectorCredentialStore.store

    async def paused_store(
        self: ConnectorCredentialStore, integration_id: str, credential: ConnectorCredential
    ) -> None:
        storing.set()
        await may_finish.wait()
        await real_store(self, integration_id, credential)

    monkeypatch.setattr(ConnectorCredentialStore, "store", paused_store)
    write_back = asyncio.create_task(keep_login_current(user_id, CONNECTOR_ID, used, _login("new")))
    await asyncio.wait_for(storing.wait(), timeout=10)

    disconnect = asyncio.create_task(MCPTokenStore(user_id).delete_credentials(CONNECTOR_ID))
    await asyncio.wait_for(lock_refused.wait(), timeout=10)
    assert not disconnect.done()

    may_finish.set()
    await asyncio.wait_for(asyncio.gather(write_back, disconnect), timeout=10)

    assert await _rows(pg_engine, user_id) == 0
    assert await store.get(CONNECTOR_ID, CredentialPurpose.RUN) is None


async def test_a_write_back_after_a_disconnect_stores_nothing(
    pg_engine: AsyncEngine, user_id: str, make_connector_row: Callable[[str, str], Awaitable[None]]
) -> None:
    await make_connector_row(user_id, CONNECTOR_ID)
    store = ConnectorCredentialStore(user_id)
    used = _login("old")
    await store.store(CONNECTOR_ID, used)
    await MCPTokenStore(user_id).delete_credentials(CONNECTOR_ID)

    await keep_login_current(user_id, CONNECTOR_ID, used, _login("new"))

    assert await _rows(pg_engine, user_id) == 0
    assert await store.get(CONNECTOR_ID, CredentialPurpose.RUN) is None
