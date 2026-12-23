"""What the Composio OAuth callback does once the route has consumed its state.

The route owns the redirect URLs; this module verifies the connected account
and records it on the integration.
"""

import asyncio
from dataclasses import dataclass
from typing import Final, Literal

from composio_client.types import ConnectedAccountRetrieveResponse
from fastapi import BackgroundTasks

from app.config.settings import settings
from app.constants.integrations import AccountConnectOutcome
from app.constants.log_tags import LogTag
from app.services.analytics_service import capture
from app.services.composio.auth_config_resolver import integration_for_auth_config
from app.services.composio.composio_service import get_composio_service
from app.services.integrations.integration_account_lifecycle import AccountLimitReached
from app.services.oauth.oauth_service import handle_oauth_connection
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import IntegrationConnected
from shared.py.wide_events import log

_AUTHORIZED: Final = "ACTIVE"
_AUTHORIZED_RETRIES: Final = 3
_AUTHORIZED_RETRY_SECONDS: Final = 1.0


@dataclass(frozen=True)
class ConnectionCompleted:
    user_id: str
    integration_id: str
    provider: str
    outcome: AccountConnectOutcome


@dataclass(frozen=True)
class ConnectionRejected:
    reason: Literal[
        "account_not_found",
        "user_missing",
        "config_missing",
        "user_mismatch",
        "account_limit",
        "not_authorized",
    ]


async def _authorized_account(
    connected_account_id: str,
) -> ConnectedAccountRetrieveResponse | None:
    """Read the account, giving Composio a moment to mark a sign-in that just ended as authorized."""
    composio_service = get_composio_service()
    account = await asyncio.to_thread(
        composio_service.get_connected_account_by_id, connected_account_id
    )
    for _ in range(_AUTHORIZED_RETRIES if settings.CONNECT_STARTER_CHECK else 0):
        if account is None or account.status == _AUTHORIZED:
            break
        await asyncio.sleep(_AUTHORIZED_RETRY_SECONDS)
        account = await asyncio.to_thread(
            composio_service.get_connected_account_by_id, connected_account_id
        )
    return account


async def complete_composio_connection(
    connected_account_id: str,
    *,
    expected_user_id: str,
    background_tasks: BackgroundTasks,
    replaces_account_id: str = "",  # pragma: no mutate — any id no account has means a new one
) -> ConnectionCompleted | ConnectionRejected:
    """Verify the connected account against the state token and record the connection."""
    connected_account = await _authorized_account(connected_account_id)
    if not connected_account:
        log.error(
            f"{LogTag.OAUTH} Connected account not found",
            connected_account_id=connected_account_id,
        )
        return ConnectionRejected(reason="account_not_found")

    if settings.CONNECT_STARTER_CHECK and connected_account.status != _AUTHORIZED:
        log.warning(
            f"{LogTag.OAUTH} Callback arrived before its account was authorized",
            connected_account_id=connected_account_id,
            status=connected_account.status,
        )
        return ConnectionRejected(reason="not_authorized")

    config_id = connected_account.auth_config.id
    user_id = connected_account.user_id
    if not user_id:
        log.error(
            f"{LogTag.OAUTH} User ID missing for account",
            connected_account_id=connected_account_id,
        )
        return ConnectionRejected(reason="user_missing")

    integration_config = await integration_for_auth_config(config_id)
    if not integration_config:
        log.error(
            f"{LogTag.OAUTH} Integration config not found",
            auth_config_id=config_id,
            connected_account_id=connected_account_id,
        )
        return ConnectionRejected(reason="config_missing")

    log.set(user={"id": str(user_id)})
    log.set_ns(
        "oauth",
        provider=integration_config.provider,
        integration_id=integration_config.id,
    )

    # Verify user_id matches the state token (security check)
    if str(user_id) != expected_user_id:
        log.error(
            f"{LogTag.OAUTH} User ID mismatch between state and account",
            state_user_id=expected_user_id,
            account_user_id=str(user_id),
            connected_account_id=connected_account_id,
        )
        return ConnectionRejected(reason="user_mismatch")

    connected = await handle_oauth_connection(
        user_id=str(user_id),
        integration_config=integration_config,
        background_tasks=background_tasks,
        connected_account_id=connected_account_id,
        replaces_account_id=replaces_account_id,
    )
    if isinstance(connected, AccountLimitReached):
        log.warning(
            f"{LogTag.OAUTH} Connect rejected at the per-integration account limit",
            limit=connected.limit,
            integration_id=integration_config.id,
        )
        return ConnectionRejected(reason="account_limit")
    capture(
        UserId(str(user_id)),
        IntegrationConnected(
            integration_id=integration_config.id,
            provider=integration_config.provider,
            # A further account is a new connect even when the integration had one before.
            is_reconnect=connected.outcome is not AccountConnectOutcome.ADDED,
        ),
    )
    log.info(
        f"{LogTag.OAUTH} Composio connection successful",
        user_id=str(user_id),
        integration_id=integration_config.id,
        connected_account_id=connected_account_id,
    )
    return ConnectionCompleted(
        user_id=str(user_id),
        integration_id=integration_config.id,
        provider=integration_config.provider,
        outcome=connected.outcome,
    )
