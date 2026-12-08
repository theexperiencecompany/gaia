"""The grant lifecycle of connected apps: consent, rotation, revocation and listing."""

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final
import uuid

from pydantic import BaseModel, ConfigDict, SecretStr
from sqlalchemy import ColumnElement, Select, and_, literal, not_, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants.connected_apps import CONNECTED_APP_GRANT_IDLE_EXPIRY
from app.db.postgresql import get_db_session
from app.models.connected_app import (
    ConnectedAppClient,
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
    ConnectedAppAccessNarrowed,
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


#: Called with a grant's id and its user once a change to the grant committed; a raise propagates.
GrantHook = Callable[[str, str], Awaitable[None]]

_grant_ended: list[GrantHook] = []
_grant_narrowed: list[GrantHook] = []


def on_grant_ended(hook: GrantHook) -> GrantHook:
    """Run hook for every grant a revocation ends, whatever ended it."""
    _grant_ended.append(hook)
    return hook


def on_grant_narrowed(hook: GrantHook) -> GrantHook:
    """Run hook each time a live grant is narrowed to read."""
    _grant_narrowed.append(hook)
    return hook


def _live() -> ColumnElement[bool]:
    idle_since = datetime.now(UTC) - CONNECTED_APP_GRANT_IDLE_EXPIRY
    return and_(_IS_ACTIVE, ConnectedAppGrant.last_seen_at >= idle_since)


@dataclass(frozen=True, slots=True)
class GrantedApp:
    """A live grant with the app it was given to: what Settings lists, narrows and disconnects."""

    grant: ConnectedAppGrant
    client: ConnectedAppClient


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
    for grant_id, user_id in revoked:
        for hook in _grant_ended:
            await hook(grant_id, user_id)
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


async def grant_for_refresh_token(refresh_token: str) -> ConnectedAppGrant | None:
    """Find the ACTIVE grant whose current or previous refresh hash matches; read-only.

    The previous hash counts on purpose: the library loads a token before it exchanges it,
    and a load that dropped a replayed token would answer invalid_grant without reaching
    rotate(), where reuse revokes the grant. ACTIVE rather than live for the same reason,
    so an idle grant reaches rotate() and is recorded as revoked for IDLE.
    """
    token_hash = hash_refresh_token(refresh_token)
    async with get_db_session() as session:
        return (
            await session.execute(
                select(ConnectedAppGrant).where(
                    _IS_ACTIVE,
                    or_(
                        ConnectedAppGrant.refresh_token_hash == token_hash,
                        ConnectedAppGrant.previous_refresh_token_hash == token_hash,
                    ),
                )
            )
        ).scalar_one_or_none()


async def revoke_grant_by_app(grant_id: str) -> bool:
    """End a grant because its app revoked its refresh token; False when the grant is not live."""
    async with get_db_session() as session:
        revoked = await _revoke_and_report(
            session, ConnectedAppRevokeReason.CLIENT, _live(), ConnectedAppGrant.id == grant_id
        )
    return revoked > 0


async def live_grant_for_app(user_id: str, client_id: str) -> ConnectedAppGrant | None:
    """Find the user's live grant to one app, if any."""
    async with get_db_session() as session:
        return (
            await session.execute(
                select(ConnectedAppGrant).where(
                    ConnectedAppGrant.user_id == user_id,
                    ConnectedAppGrant.client_id == client_id,
                    _live(),
                )
            )
        ).scalar_one_or_none()


def _granted_apps(user_id: str) -> Select[tuple[ConnectedAppGrant, ConnectedAppClient]]:
    return (
        select(ConnectedAppGrant, ConnectedAppClient)
        .join(ConnectedAppClient, ConnectedAppClient.client_id == ConnectedAppGrant.client_id)
        .where(ConnectedAppGrant.user_id == user_id, _live())
    )


async def narrow_to_read(user_id: str, grant_id: str) -> GrantedApp | None:
    """Drop write from one of the user's live grants; the app's next request sees it.

    Idempotent: a read-only grant stays read-only and is still returned. None when the grant
    is not the user's or not live.
    """
    async with get_db_session() as session:
        found = (
            await session.execute(_granted_apps(user_id).where(ConnectedAppGrant.id == grant_id))
        ).one_or_none()
        if found is None:
            return None
        grant, client = found._t
        narrowed = ConnectedAppScope.WRITE in grant.scopes
        if narrowed:
            grant.scopes = [ConnectedAppScope.READ]
            await session.commit()
            # The commit expired both rows; load them again before they leave the session.
            await session.refresh(grant)
            await session.refresh(client)
    if narrowed:
        log.audit("connected app grant narrowed", actor=user_id, resource=grant_id)
        capture(UserId(user_id), ConnectedAppAccessNarrowed(registration=client.registration.value))
    # Every time, not only on the change: narrowing again finishes a hook that failed the last time.
    for hook in _grant_narrowed:
        await hook(grant_id, user_id)
    return GrantedApp(grant=grant, client=client)


async def list_connected_apps(user_id: str) -> list[GrantedApp]:
    """List the user's live grants with their apps, newest first."""
    async with get_db_session() as session:
        rows = await session.execute(
            _granted_apps(user_id).order_by(ConnectedAppGrant.created_at.desc())
        )
        return [GrantedApp(grant=grant, client=client) for grant, client in rows.tuples()]
