"""Provider-confirmed connection truth for user_integrations rows.

A created row records an attempt, not a grant. This module is the only writer
that turns a stored status into a verified one: it asks the provider
(Composio's active-account list, or the MCP token store for auth-MCPs)
whether the grant is live, then records the confirmed status with a fresh
last_verified_at.

Promotion is the point: a created row whose OAuth callback was lost becomes
connected here. Demotion is deliberately narrow — auth-MCP credentials are
checked locally and authoritatively, while a negative Composio batch read
cannot tell "dead grant" from "provider outage", so a stored CONNECTED is
confirmed (stamped) rather than expired on a negative read. Death of a
Composio grant stays with the webhook and tool-execution reconciliation that
already own it.
"""

from datetime import UTC, datetime, timedelta
from typing import TypeGuard

from app.config.oauth_config import get_integration_by_id
from app.constants.integrations import (
    MANAGED_BY_COMPOSIO,
    MANAGED_BY_MCP,
    IntegrationStatus,
)
from app.db.repositories.user_integrations import user_integration_repository
from app.models.integration_models import UserIntegrationDocument
from app.models.oauth_models import OAuthIntegration
from app.services.composio.composio_service import get_composio_service
from app.services.integrations.hooks import IntegrationConnection
from app.services.integrations.user_integration_status import (
    announce_integration_changed,
    publish_connected,
)
from app.services.integrations.user_integrations import invalidate_user_integration_caches
from app.services.mcp.mcp_token_store import MCPTokenStore
from shared.py.wide_events import log

#: How old a verification may be before the daily sweep re-checks it.
STALE_AFTER = timedelta(hours=12)

#: Page cap for one sweep drain (page size is the caller's limit).
_SWEEP_MAX_PAGES = 10


async def _composio_connected(user_id: str, providers: list[str]) -> dict[str, bool]:
    """Return provider liveness for Composio toolkits; an error reads every one as False."""
    if not providers:
        return {}
    return await get_composio_service().check_connection_status(providers, user_id)


async def _composio_status(
    doc: UserIntegrationDocument, integration: OAuthIntegration, user_id: str
) -> IntegrationStatus | None:
    """Return provider liveness for one Composio toolkit; None when unverifiable right now."""
    try:
        live = await _composio_connected(user_id, [integration.provider])
    except Exception as e:
        # Provider unregistered or unreachable: no stamp may claim verification.
        log.warning(
            "Composio liveness check failed; row left unverified",
            integration_id=integration.id,
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        return None
    if live.get(integration.provider, False):
        # A live grant GAIA has no resolvable primary account for (lost OAuth
        # callback, or the primary was removed) must not promote: CONNECTED
        # with nothing to act as breaks every pinned-account tool.
        primary = next(
            (a for a in doc.accounts if a.id == doc.primary_account_id),
            None,
        )
        if primary is not None:
            return IntegrationStatus.CONNECTED
        return doc.status
    if doc.status == IntegrationStatus.CONNECTED:
        # A negative read cannot tell a dead grant from an outage;
        # confirm-and-stamp, never demote on it.
        return IntegrationStatus.CONNECTED
    return doc.status


async def _mcp_status(
    doc: UserIntegrationDocument, integration: OAuthIntegration, user_id: str
) -> IntegrationStatus:
    """Token-store truth for one auth-MCP: connected, expired, or not yet granted."""
    connected = await MCPTokenStore(user_id).are_connected([integration.id])
    if connected.get(integration.id, False):
        return IntegrationStatus.CONNECTED
    return IntegrationStatus.EXPIRED if doc.connected_at is not None else IntegrationStatus.CREATED


def _is_auth_mcp(integration: OAuthIntegration | None) -> TypeGuard[OAuthIntegration]:
    return (
        integration is not None
        and integration.managed_by == MANAGED_BY_MCP
        and integration.mcp_config is not None
        and integration.mcp_config.requires_auth
    )


async def verify_user_integration(user_id: str, integration_id: str) -> IntegrationStatus | None:
    """Confirm one row against its provider and record the result. None when no row exists."""
    doc = await user_integration_repository.get_for_user(user_id, integration_id)
    if doc is None:
        return None

    integration = get_integration_by_id(integration_id)
    status: IntegrationStatus
    if integration is not None and integration.managed_by == MANAGED_BY_COMPOSIO:
        composio_status = await _composio_status(doc, integration, user_id)
        if composio_status is None:
            return doc.status
        status = composio_status
    elif _is_auth_mcp(integration):
        status = await _mcp_status(doc, integration, user_id)
    else:
        # Built-ins and no-auth integrations: the stored status is the grant.
        status = doc.status

    now = datetime.now(UTC)
    if (
        status == doc.status
        and doc.last_verified_at is not None
        and now - doc.last_verified_at < STALE_AFTER
    ):
        return status
    written = await user_integration_repository.record_verification(
        user_id,
        integration_id,
        status=status,
        expected_status=doc.status,
        expected_last_verified_at=doc.last_verified_at,
    )
    if not written:
        # The row moved during the lookup: a callback completed (report its
        # state and its own cache busting) or the row was deleted (None).
        fresh = await user_integration_repository.get_for_user(user_id, integration_id)
        return fresh.status if fresh is not None else None
    # Derived caches (OAUTH_STATUS, tool snapshots) are not repository-managed:
    # bust them here or a promotion reads stale for up to their TTL.
    await invalidate_user_integration_caches(user_id)
    if status == IntegrationStatus.CONNECTED and doc.status != IntegrationStatus.CONNECTED:
        # A recovery promotion is a real connection: sync the workspace,
        # notify open pages, and release anyone waiting on INTEGRATION_CONNECTED.
        await publish_connected(
            IntegrationConnection(
                user_id=user_id,
                integration_id=integration_id,
                account=None,
                newly_connected=doc.connected_at is None,
                reconnected=doc.connected_at is not None,
                primary_live=True,
            )
        )
    elif status == IntegrationStatus.EXPIRED and doc.status != IntegrationStatus.EXPIRED:
        await announce_integration_changed(user_id, integration_id)
    return status


async def reconcile_stale_integrations(
    *, limit: int = 500, stale_after: timedelta = STALE_AFTER
) -> int:
    """Verify every row never verified or verified before the stale horizon.

    Batched per user: one Composio batch read and one token-store read cover a
    user's rows. Returns how many rows were verified.
    """
    before = datetime.now(UTC) - stale_after
    verified = 0
    attempted: list[tuple[str, str]] = []
    # Drain bounded pages, excluding rows already attempted this sweep: a row
    # whose check keeps failing keeps its old timestamp and would otherwise
    # refill the first page every day, starving every row behind it.
    for _page in range(_SWEEP_MAX_PAGES):
        rows = await user_integration_repository.list_unverified(
            before=before, limit=limit, exclude=attempted
        )
        if not rows:
            break
        for row in rows:
            attempted.append((row.user_id, row.integration_id))
            try:
                if await verify_user_integration(row.user_id, row.integration_id) is not None:
                    verified += 1
            except Exception as e:
                log.warning(
                    "Integration verification failed; row left as stored",
                    integration_id=row.integration_id,
                    user_id=row.user_id,
                    error_type=type(e).__name__,
                    error=str(e),
                )
        if len(rows) < limit:
            break
    log.info(
        "Integration reconciliation sweep finished",
        users=len({user_id for user_id, _ in attempted}),
        rows=len(attempted),
        verified=verified,
    )
    return verified
