"""The grant lifecycle of connected apps: consent, rotation, revocation and listing."""

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Final
import uuid

from pydantic import BaseModel, ConfigDict, SecretStr
from sqlalchemy import ColumnElement, and_, literal, not_, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants.connected_apps import CONNECTED_APP_GRANT_IDLE_EXPIRY
from app.db.postgresql import get_db_session
from app.models.connected_app import (
    ConnectedAppGrant,
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
    ConnectedAppScope,
)
from app.services.analytics_service import capture
from app.services.refresh_credential import (
    CredentialRevoked,
    RotatedCredential,
    generate_refresh_token,
    hash_refresh_token,
    rotate_refresh_credential,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.connected_apps import (
    ConnectedAppAuthorized,
    ConnectedAppRegistrationName,
    ConnectedAppRevoked,
)
from shared.py.wide_events import log

# A literal, not $1: under a cached generic plan Postgres cannot prove status = $1 implies
# the partial index's predicate, so the upsert finds no ON CONFLICT arbiter.
_IS_ACTIVE: Final = ConnectedAppGrant.status == literal(
    ConnectedAppGrantStatus.ACTIVE.value, literal_execute=True
)


def _live() -> ColumnElement[bool]:
    idle_since = datetime.now(UTC) - CONNECTED_APP_GRANT_IDLE_EXPIRY
    return and_(_IS_ACTIVE, ConnectedAppGrant.last_seen_at >= idle_since)


class IssuedGrant(BaseModel):
    """A consent's outcome: the grant and the refresh token that only its holder ever sees."""

    model_config = ConfigDict(frozen=True)

    grant_id: str
    refresh_token: SecretStr


async def authorize_grant(
    user_id: str,
    client_id: str,
    scopes: Iterable[ConnectedAppScope],
    registration: ConnectedAppRegistrationName,
) -> IssuedGrant:
    """Record a user's consent for an app, replacing the scopes and refresh token of a grant it already holds.

    A grant idle past CONNECTED_APP_GRANT_IDLE_EXPIRY has expired, so consent revokes it as idle
    and issues a fresh grant.
    """
    granted = ConnectedAppScope.granted_by(scopes)
    refresh_token = generate_refresh_token()
    new_id = str(uuid.uuid4())
    insertion = insert(ConnectedAppGrant).values(
        id=new_id,
        user_id=user_id,
        client_id=client_id,
        scopes=granted,
        refresh_token_hash=hash_refresh_token(refresh_token),
        last_seen_at=datetime.now(UTC),
    )
    upsert = insertion.on_conflict_do_update(
        index_elements=[ConnectedAppGrant.user_id, ConnectedAppGrant.client_id],
        index_where=_IS_ACTIVE,
        set_={
            ConnectedAppGrant.scopes: insertion.excluded.scopes,
            ConnectedAppGrant.refresh_token_hash: insertion.excluded.refresh_token_hash,
            ConnectedAppGrant.previous_refresh_token_hash: None,
            ConnectedAppGrant.last_seen_at: insertion.excluded.last_seen_at,
        },
    ).returning(ConnectedAppGrant.id)
    async with get_db_session() as session:
        await _revoke_and_report(
            session,
            ConnectedAppRevokeReason.IDLE,
            ConnectedAppGrant.user_id == user_id,
            ConnectedAppGrant.client_id == client_id,
            not_(_live()),
        )
        grant_id = (await session.execute(upsert)).scalar_one()
        await session.commit()

    reauthorized = grant_id != new_id
    capture(
        UserId(user_id),
        ConnectedAppAuthorized(
            registration=registration,
            access="read_write" if ConnectedAppScope.WRITE in granted else "read",
            reauthorized=reauthorized,
        ),
    )
    log.set(connected_app={"operation": "authorize", "grant_id": grant_id})
    return IssuedGrant(grant_id=grant_id, refresh_token=SecretStr(refresh_token))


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


async def revoke_grant(user_id: str, grant_id: str) -> bool:
    """Disconnect one of a user's apps; False when they hold no such live grant."""
    async with get_db_session() as session:
        revoked = await _revoke_and_report(
            session,
            ConnectedAppRevokeReason.USER,
            _live(),
            ConnectedAppGrant.id == grant_id,
            ConnectedAppGrant.user_id == user_id,
        )
    return revoked > 0


async def revoke_all_for_removed_member(user_id: str) -> int:
    """Disconnect every app of a member removed from a self-host instance; returns how many."""
    async with get_db_session() as session:
        return await _revoke_and_report(
            session,
            ConnectedAppRevokeReason.MEMBER_REMOVED,
            _live(),
            ConnectedAppGrant.user_id == user_id,
        )


async def get_active_grant(grant_id: str) -> ConnectedAppGrant | None:
    """Read a grant fresh from its row on every call; None once it is not live or unknown."""
    async with get_db_session() as session:
        return (
            await session.execute(
                select(ConnectedAppGrant).where(ConnectedAppGrant.id == grant_id, _live())
            )
        ).scalar_one_or_none()


async def list_active_grants(user_id: str) -> list[ConnectedAppGrant]:
    """List a user's live grants, newest first."""
    async with get_db_session() as session:
        return list(
            (
                await session.execute(
                    select(ConnectedAppGrant)
                    .where(ConnectedAppGrant.user_id == user_id, _live())
                    .order_by(ConnectedAppGrant.created_at.desc())
                )
            ).scalars()
        )
