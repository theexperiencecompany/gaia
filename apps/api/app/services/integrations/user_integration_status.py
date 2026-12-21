"""
User integration status management.

This module is separated to avoid circular imports between
oauth_service.py and integration_service.py.
"""

from collections.abc import Awaitable

from app.constants.cache import USER_INTEGRATION_CACHE_PATTERNS
from app.constants.integrations import (
    INTEGRATION_STATUS_UPDATE_EVENT,
    IntegrationStatus,
    ToolsSetup,
)
from app.constants.log_tags import LogTag
from app.constants.waits import WaitCondition
from app.core.websocket_manager import websocket_manager
from app.db.repositories.errors import RepositoryError
from app.db.repositories.user_integrations import ConnectTransition, user_integration_repository
from app.decorators.caching import CacheInvalidator
from app.services.integrations.hook_registry import emit_connected
from app.services.integrations.hooks import IntegrationConnection
from app.services.integrations.user_integrations import invalidate_user_integration_caches
from app.services.integrations_fs import schedule_user_integrations_sync
from app.services.wait_service import report_wait_met
from shared.py.wide_events import log


async def announce_integration_changed(user_id: str, integration_id: str) -> None:
    """Tell the user's open clients to re-read one integration's catalog entry, after its write succeeded."""
    await websocket_manager.announce(
        user_id,
        {"type": INTEGRATION_STATUS_UPDATE_EVENT, "data": {"integration_id": integration_id}},
    )


async def publish_connected(connection: IntegrationConnection) -> None:
    """Reflect a new connection in the workspace VFS, its hook subscribers, any open page and its waiters."""
    user_id, integration_id = connection.user_id, connection.integration_id
    schedule_user_integrations_sync(user_id)
    await emit_connected(connection)
    await announce_integration_changed(user_id, integration_id)
    await report_wait_met(user_id, WaitCondition.INTEGRATION_CONNECTED, integration_id)


async def publish_tools_setup(
    user_id: str, integration_id: str, state: ToolsSetup, *, only_from: ToolsSetup | None = None
) -> bool:
    """Record where the integration's tool discovery stands and tell open pages; False when nothing was in only_from."""
    if not await user_integration_repository.set_tools_setup(
        user_id, integration_id, state, only_from=only_from
    ):
        return False
    await invalidate_user_integration_caches(user_id)
    await announce_integration_changed(user_id, integration_id)
    return True


@CacheInvalidator(key_patterns=USER_INTEGRATION_CACHE_PATTERNS)
async def update_user_integration_status(
    user_id: str,
    integration_id: str,
    status: IntegrationStatus,
    expired_reason: str | None = None,
) -> bool:
    """Upsert user integration status; creates the record if it doesn't exist.

    Called after an MCP connection and on the connect start; Composio
    accounts write their state through integration_accounts.save_accounts.
    """
    log.set(integration={"provider": integration_id, "action": "update_status"})

    # One conditional write decides the transition, so two callbacks landing together
    # cannot both report a new connect and queue two learner runs.
    transition: ConnectTransition | None = None
    if status == IntegrationStatus.CONNECTED:
        transition = await user_integration_repository.mark_connected(user_id, integration_id)
    else:
        success = await user_integration_repository.set_status(
            user_id,
            integration_id,
            status=status,
            expired_reason=expired_reason,
        )
        if not success:
            return False

    log.info(
        f"{LogTag.INTEGRATION} Updated user integration status to",
        user_id=user_id,
        integration_id=integration_id,
        status=status,
    )
    if transition is not None:
        await publish_connected(
            IntegrationConnection(
                user_id=user_id,
                integration_id=integration_id,
                account=None,
                newly_connected=transition.newly_connected,
                reconnected=transition.reconnected,
                primary_live=True,
            )
        )
    else:
        await announce_integration_changed(user_id, integration_id)
    return True


async def reconnect_or_unknown(
    connected_before: Awaitable[bool], integration_id: str
) -> bool | None:
    """Await the connected-before lookup for an OAuth callback; None when the database cannot answer.

    It only labels integration:connected, so like the callbacks' own best-effort
    status write it must never fail the connect the user just completed.
    """
    try:
        return await connected_before
    except RepositoryError as e:
        log.warning(
            f"{LogTag.INTEGRATION} Could not tell whether the connect is a reconnect",
            integration_id=integration_id,
            error_type=type(e).__name__,
        )
        return None
