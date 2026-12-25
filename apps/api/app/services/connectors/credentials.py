"""A user's connector credential in the encrypted store: read it for a call, store it, keep a login current."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from app.constants.integrations import ConnectMode
from app.constants.log_tags import LogTag
from app.db.repositories.user_integrations import user_integration_repository
from app.models.connector_credentials import (
    CliLoginCredential,
    ConnectorCredential,
)
from app.models.connector_models import ConnectorSpec
from app.services.integrations.catalog_lookup import is_shipped
from app.services.integrations.connect_request import request_integration_connection
from app.services.mcp.connector_credential_store import ConnectorCredentialStore
from app.services.mcp.credential_cipher import CredentialPurpose
from app.services.mcp.mcp_token_store import MCPTokenStore
from shared.py.wide_events import log


async def connection_approves(user_id: str, connector_id: str, spec: ConnectorSpec) -> bool:
    """Say whether the user's connect is live and covers this spec.

    False means the connect card asks: never connected, disconnected, or the spec changed since
    in a way that connect does not cover (UserIntegrationDocument.approves_connector).
    """
    record = await user_integration_repository.get_for_user(user_id, connector_id)
    return record is not None and record.approves_connector(spec, shipped=is_shipped(spec))


async def ask_to_connect(user_id: str, connector_id: str, name: str) -> str:
    """Show the connector's connect card: a reconnect when the user used it before and has not disconnected.

    Its key died or its spec changed since, and a reconnect keeps the connector they chose
    where a first connect may offer a sibling that reaches the same provider.
    """
    record = await user_integration_repository.get_for_user(user_id, connector_id)
    used = record is not None and record.is_connector_to_reconnect
    return await request_integration_connection(
        connector_id, name, user_id, mode=ConnectMode.RECONNECT if used else ConnectMode.CONNECT
    )


async def approved_credential(
    user_id: str, connector_id: str, spec: ConnectorSpec
) -> ConnectorCredential | None:
    """Return the user's credential for a call when their connect approved this exact spec, else None."""
    if not await connection_approves(user_id, connector_id, spec):
        return None
    return await ConnectorCredentialStore(user_id).get(connector_id, CredentialPurpose.RUN)


@asynccontextmanager
async def holding_credential(
    user_id: str, connector_id: str, used: ConnectorCredential
) -> AsyncGenerator[bool]:
    """Hold the connection still, and say whether used is still what it stores.

    The lock is the one a connect, a disconnect and a login write-back hold.
    """
    async with MCPTokenStore(user_id).grant_lock(connector_id).hold():
        yield (
            await ConnectorCredentialStore(user_id).get(connector_id, CredentialPurpose.REFRESH)
            == used
        )


async def keep_login_current(
    user_id: str,
    connector_id: str,
    used: ConnectorCredential,
    refreshed: CliLoginCredential,
) -> None:
    """Store what a call's CLI rewrote, unless the user disconnected or reconnected meanwhile."""
    async with holding_credential(user_id, connector_id, used) as is_current:
        if not is_current:
            log.set_ns("connector", login_refresh="superseded")
            return
        await ConnectorCredentialStore(user_id).store(connector_id, refreshed)
    log.set_ns("connector", login_refresh="stored")
    log.info(
        f"{LogTag.INTEGRATION} Connector login refreshed by its CLI", connector_id=connector_id
    )
