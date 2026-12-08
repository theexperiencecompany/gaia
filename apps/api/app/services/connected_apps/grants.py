"""The grant lifecycle of connected apps: rotation and revocation."""

from datetime import UTC, datetime
from typing import Final

from sqlalchemy import ColumnElement, and_, not_, or_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants.connected_apps import CONNECTED_APP_GRANT_IDLE_EXPIRY
from app.db.postgresql import get_db_session
from app.models.connected_app import (
    ConnectedAppGrant,
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
)
from app.services.analytics_service import capture
from app.services.refresh_credential import (
    CredentialRevoked,
    RotatedCredential,
    hash_refresh_token,
    rotate_refresh_credential,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.connected_apps import ConnectedAppRevoked
from shared.py.wide_events import log

_IS_ACTIVE: Final = ConnectedAppGrant.status == ConnectedAppGrantStatus.ACTIVE


def _live() -> ColumnElement[bool]:
    idle_since = datetime.now(UTC) - CONNECTED_APP_GRANT_IDLE_EXPIRY
    return and_(_IS_ACTIVE, ConnectedAppGrant.last_seen_at >= idle_since)


async def rotate(refresh_token: str) -> RotatedCredential:
    """Exchange a grant's refresh token for its replacement, revoking the grant on a replay.

    Raises InvalidRefreshToken for an unknown or replayed token and CredentialRevoked for a
    revoked or idle grant. RetryRecordNotStored leaves the grant and token untouched, so it is
    a temporary failure to retry, never an invalid token.
    """
    await _expire_if_idle(refresh_token)
    return await rotate_refresh_credential(ConnectedAppGrant, refresh_token, _revoke_replayed)


async def _expire_if_idle(refresh_token: str) -> None:
    token_hash = hash_refresh_token(refresh_token)
    async with get_db_session() as session:
        expired = await _revoke_and_report(
            session,
            ConnectedAppRevokeReason.IDLE,
            or_(
                ConnectedAppGrant.refresh_token_hash == token_hash,
                ConnectedAppGrant.previous_refresh_token_hash == token_hash,
            ),
            not_(_live()),
        )
    if expired:
        raise CredentialRevoked


async def _revoke_replayed(session: AsyncSession, grant: ConnectedAppGrant) -> None:
    log.warning(
        "[connected_apps] refresh token reuse detected, revoking the grant", grant_id=grant.id
    )
    await _revoke_and_report(
        session, ConnectedAppRevokeReason.REFRESH_REUSE, ConnectedAppGrant.id == grant.id
    )


async def _revoke_and_report(
    session: AsyncSession, reason: ConnectedAppRevokeReason, *matching: ColumnElement[bool]
) -> int:
    revoked = (
        await session.execute(
            update(ConnectedAppGrant)
            .where(_IS_ACTIVE, *matching)
            .values(
                status=ConnectedAppGrantStatus.REVOKED,
                revoked_at=datetime.now(UTC),
                revoke_reason=reason,
            )
            .returning(ConnectedAppGrant.id, ConnectedAppGrant.user_id)
        )
    ).all()
    await session.commit()
    for grant_id, user_id in revoked:
        log.audit("connected app grant revoked", actor=user_id, resource=grant_id, reason=reason)
        capture(UserId(user_id), ConnectedAppRevoked(reason=reason.value))
    return len(revoked)


async def revoke_all_for_removed_member(user_id: str) -> int:
    """Disconnect every app of a member removed from a self-host instance; returns how many."""
    async with get_db_session() as session:
        return await _revoke_and_report(
            session,
            ConnectedAppRevokeReason.MEMBER_REMOVED,
            _live(),
            ConnectedAppGrant.user_id == user_id,
        )
