"""A user's connector credential in the encrypted store: read it for a call, store it, keep a login current."""

from app.constants.log_tags import LogTag
from app.db.repositories.user_integrations import user_integration_repository
from app.models.connector_auth import (
    CliLoginCredential,
    ConnectorCredential,
    dump_credential,
    load_credential,
)
from app.models.connector_models import ConnectorSpec
from app.services.mcp.mcp_token_store import MCPTokenStore
from shared.py.wide_events import log


async def connection_approves(user_id: str, connector_id: str, spec: ConnectorSpec) -> bool:
    """Say whether the user's connect is live and approved this exact spec.

    False means the connect card asks: never connected, disconnected, or the spec changed since.
    """
    record = await user_integration_repository.get_for_user(user_id, connector_id)
    return record is not None and record.approves_connector(spec.trust_fingerprint())


async def _stored(user_id: str, connector_id: str) -> ConnectorCredential | None:
    stored = await MCPTokenStore(user_id).get_bearer_token(connector_id)
    return None if stored is None else load_credential(stored)


async def approved_credential(
    user_id: str, connector_id: str, spec: ConnectorSpec
) -> ConnectorCredential | None:
    """Return the user's credential when their connect approved this exact spec, else None."""
    if not await connection_approves(user_id, connector_id, spec):
        return None
    return await _stored(user_id, connector_id)


async def store_credential(
    user_id: str, connector_id: str, credential: ConnectorCredential
) -> None:
    """Store the credential, encrypted, as the user's one connection to the connector."""
    await MCPTokenStore(user_id).store_bearer_token(connector_id, dump_credential(credential))


async def keep_login_current(
    user_id: str,
    connector_id: str,
    used: ConnectorCredential,
    refreshed: CliLoginCredential,
) -> None:
    """Store what a call's CLI rewrote, unless the user disconnected or reconnected meanwhile."""
    store = MCPTokenStore(user_id)
    # The lock a disconnect holds too: a write-back never resurrects a forgotten login.
    async with store.grant_lock(connector_id).hold():
        if await _stored(user_id, connector_id) != used:
            log.set_ns("connector", login_refresh="superseded")
            return
        await store_credential(user_id, connector_id, refreshed)
    log.set_ns("connector", login_refresh="stored")
    log.info(
        f"{LogTag.INTEGRATION} Connector login refreshed by its CLI", connector_id=connector_id
    )
