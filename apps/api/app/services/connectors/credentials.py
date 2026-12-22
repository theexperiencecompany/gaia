"""A user's connector credential in the encrypted store: read it for a call, store it, keep a login current."""

from app.constants.log_tags import LogTag
from app.db.repositories.user_integrations import user_integration_repository
from app.models.connector_credentials import (
    CliLoginCredential,
    ConnectorCredential,
)
from app.models.connector_models import ConnectorSpec
from app.services.integrations.catalog_lookup import is_shipped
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


async def approved_credential(
    user_id: str, connector_id: str, spec: ConnectorSpec
) -> ConnectorCredential | None:
    """Return the user's credential for a call when their connect approved this exact spec, else None."""
    if not await connection_approves(user_id, connector_id, spec):
        return None
    return await ConnectorCredentialStore(user_id).get(connector_id, CredentialPurpose.RUN)


async def keep_login_current(
    user_id: str,
    connector_id: str,
    used: ConnectorCredential,
    refreshed: CliLoginCredential,
) -> None:
    """Store what a call's CLI rewrote, unless the user disconnected or reconnected meanwhile."""
    store = ConnectorCredentialStore(user_id)
    # The lock a disconnect holds too: a write-back never resurrects a forgotten login.
    async with MCPTokenStore(user_id).grant_lock(connector_id).hold():
        stored = await store.get(connector_id, CredentialPurpose.REFRESH)
        if stored != used:
            log.set_ns("connector", login_refresh="superseded")
            return
        await store.store(connector_id, refreshed)
    log.set_ns("connector", login_refresh="stored")
    log.info(
        f"{LogTag.INTEGRATION} Connector login refreshed by its CLI", connector_id=connector_id
    )
