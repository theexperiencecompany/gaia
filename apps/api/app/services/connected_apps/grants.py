"""The grant lifecycle of connected apps: consent, per-device credentials, rotation, revocation and listing."""

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final
import uuid

from pydantic import BaseModel, ConfigDict, SecretStr
from sqlalchemy import ColumnElement, Select, and_, exists, literal, not_, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants.connected_apps import CONNECTED_APP_GRANT_IDLE_EXPIRY
from app.db.postgresql import get_db_session
from app.models.connected_app import (
    ConnectedAppAccess,
    ConnectedAppClient,
    ConnectedAppCredential,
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
    ConnectedAppAccessName,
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


_CREDENTIAL_IS_ACTIVE: Final = ConnectedAppCredential.status == ConnectedAppGrantStatus.ACTIVE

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


def _holds(token_hash: str) -> ColumnElement[bool]:
    return or_(
        ConnectedAppCredential.refresh_token_hash == token_hash,
        ConnectedAppCredential.previous_refresh_token_hash == token_hash,
    )


def _held() -> Select[tuple[ConnectedAppCredential, ConnectedAppGrant]]:
    return select(ConnectedAppCredential, ConnectedAppGrant).join(
        ConnectedAppGrant, ConnectedAppGrant.id == ConnectedAppCredential.grant_id
    )


@dataclass(frozen=True, slots=True)
class GrantedApp:
    """A live grant with the app it was given to: what Settings lists, narrows and disconnects."""

    grant: ConnectedAppGrant
    client: ConnectedAppClient


@dataclass(frozen=True, slots=True)
class HeldCredential:
    """One device's credential with the grant it sits under."""

    credential: ConnectedAppCredential
    grant: ConnectedAppGrant

    @property
    def access(self) -> ConnectedAppAccess:
        """The grant's live scopes capped by this device's ceiling."""
        return ConnectedAppAccess.of(self.grant.scopes).capped_by(
            ConnectedAppAccess.of(self.credential.scopes)
        )


class IssuedGrant(BaseModel):
    """A consent's outcome: the grant, the device's credential and the refresh token only that device ever sees."""

    model_config = ConfigDict(frozen=True)

    grant_id: str
    credential_id: str
    refresh_token: SecretStr


async def authorize_grant(
    user_id: str,
    client_id: str,
    scopes: Iterable[ConnectedAppScope],
    registration: ConnectedAppRegistrationName,
) -> IssuedGrant:
    """Record a user's consent on one device: widen the app's grant to it and give the device its own credential.

    The grant holds every scope consented since it was made or last narrowed, so a consent on a
    second device leaves the first device's credential and ceiling as they were. A grant idle past
    CONNECTED_APP_GRANT_IDLE_EXPIRY has expired, so consent revokes it as idle and issues a fresh one.
    """
    consented = ConnectedAppScope.granted_by(scopes)
    refresh_token = generate_refresh_token()
    now = datetime.now(UTC)
    new_id = str(uuid.uuid4())
    credential_id = str(uuid.uuid4())
    async with get_db_session() as session:
        await _revoke_and_report(
            session,
            ConnectedAppRevokeReason.IDLE,
            ConnectedAppGrant.user_id == user_id,
            ConnectedAppGrant.client_id == client_id,
            not_(_live()),
        )
        held = (
            await session.execute(
                select(ConnectedAppGrant.scopes)
                .where(
                    ConnectedAppGrant.user_id == user_id,
                    ConnectedAppGrant.client_id == client_id,
                    _IS_ACTIVE,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        insertion = insert(ConnectedAppGrant).values(
            id=new_id,
            user_id=user_id,
            client_id=client_id,
            scopes=ConnectedAppScope.granted_by({*consented, *(held or [])}),
            last_seen_at=now,
        )
        upsert = insertion.on_conflict_do_update(
            index_elements=[ConnectedAppGrant.user_id, ConnectedAppGrant.client_id],
            index_where=_IS_ACTIVE,
            set_={
                ConnectedAppGrant.scopes: insertion.excluded.scopes,
                ConnectedAppGrant.last_seen_at: insertion.excluded.last_seen_at,
            },
        ).returning(ConnectedAppGrant.id)
        grant_id = (await session.execute(upsert)).scalar_one()
        session.add(
            ConnectedAppCredential(
                id=credential_id,
                grant_id=grant_id,
                user_id=user_id,
                scopes=consented,
                status=ConnectedAppGrantStatus.ACTIVE,
                refresh_token_hash=hash_refresh_token(refresh_token),
                last_seen_at=now,
            )
        )
        await session.commit()

    access: ConnectedAppAccessName = (
        "read_write" if ConnectedAppScope.WRITE in consented else "read"
    )
    reauthorized = grant_id != new_id
    log.audit(
        "connected app authorized",
        actor=user_id,
        resource=grant_id,
        client_id=client_id,
        access=access,
        reauthorized=reauthorized,
    )
    capture(
        UserId(user_id),
        ConnectedAppAuthorized(
            registration=registration,
            access=access,
            reauthorized=reauthorized,
        ),
    )
    log.set(
        connected_app={
            "operation": "authorize",
            "grant_id": grant_id,
            "credential_id": credential_id,
        }
    )
    return IssuedGrant(
        grant_id=grant_id, credential_id=credential_id, refresh_token=SecretStr(refresh_token)
    )


async def rotate(refresh_token: str) -> RotatedCredential:
    """Exchange one device's refresh token for its replacement; a replay ends the whole grant.

    Raises InvalidRefreshToken for an unknown or replayed token and CredentialRevoked for a
    revoked credential or a revoked or idle grant. RetryRecordNotStored leaves the credential
    and token untouched, so it is a temporary failure to retry, never an invalid token.
    """
    await _refuse_unless_grant_live(refresh_token)
    rotated = await rotate_refresh_credential(
        ConnectedAppCredential, refresh_token, _revoke_replayed
    )
    async with get_db_session() as session:
        holder = (
            select(ConnectedAppCredential.grant_id)
            .where(ConnectedAppCredential.id == rotated.credential_id)
            .scalar_subquery()
        )
        await session.execute(
            update(ConnectedAppGrant)
            .where(ConnectedAppGrant.id == holder)
            .values(last_seen_at=datetime.now(UTC))
        )
        await session.commit()
    return rotated


async def _refuse_unless_grant_live(refresh_token: str) -> None:
    """Raise CredentialRevoked when the token's grant has ended, recording an idle one as IDLE."""
    async with get_db_session() as session:
        # Columns, not the row: a loaded row would make the idle UPDATE re-evaluate in Python.
        grant = (
            await session.execute(
                select(ConnectedAppGrant.id, ConnectedAppGrant.status)
                .join(
                    ConnectedAppCredential, ConnectedAppCredential.grant_id == ConnectedAppGrant.id
                )
                .where(_holds(hash_refresh_token(refresh_token)))
            )
        ).one_or_none()
        if grant is None:
            return
        grant_id, status = grant
        if status != ConnectedAppGrantStatus.ACTIVE or await _revoke_and_report(
            session, ConnectedAppRevokeReason.IDLE, ConnectedAppGrant.id == grant_id, not_(_live())
        ):
            raise CredentialRevoked


async def _revoke_replayed(session: AsyncSession, credential: ConnectedAppCredential) -> None:
    log.warning(
        "[connected_apps] refresh token reuse detected, revoking the grant",
        grant_id=credential.grant_id,
        credential_id=credential.id,
    )
    await _revoke_and_report(
        session, ConnectedAppRevokeReason.REFRESH_REUSE, ConnectedAppGrant.id == credential.grant_id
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


async def credential_for_refresh_token(refresh_token: str) -> HeldCredential | None:
    """Find the ACTIVE credential of an ACTIVE grant whose current or previous refresh hash matches; read-only.

    The previous hash counts on purpose: the library loads a token before it exchanges it, and
    a load that dropped a replayed token would answer invalid_grant without reaching rotate(),
    where reuse revokes the grant. ACTIVE rather than live for the same reason, so an idle grant
    reaches rotate() and is recorded as revoked for IDLE.
    """
    async with get_db_session() as session:
        found = (
            await session.execute(
                _held().where(
                    _IS_ACTIVE, _CREDENTIAL_IS_ACTIVE, _holds(hash_refresh_token(refresh_token))
                )
            )
        ).one_or_none()
    return None if found is None else HeldCredential(*found._t)


async def live_credential(grant_id: str, credential_id: str) -> HeldCredential | None:
    """Read a device's credential and its grant fresh; None unless both are still live."""
    async with get_db_session() as session:
        found = (
            await session.execute(
                _held().where(
                    ConnectedAppCredential.id == credential_id,
                    ConnectedAppCredential.grant_id == grant_id,
                    _CREDENTIAL_IS_ACTIVE,
                    _live(),
                )
            )
        ).one_or_none()
    return None if found is None else HeldCredential(*found._t)


async def revoke_credential_by_app(credential_id: str) -> bool:
    """End one device's credential because its app revoked the refresh token; False when it was not active.

    The grant ends with its last active credential, as the client's doing, while it is live; an
    idle grant is left to expire as idle.
    """
    async with get_db_session() as session:
        revoked = (
            await session.execute(
                update(ConnectedAppCredential)
                .where(ConnectedAppCredential.id == credential_id, _CREDENTIAL_IS_ACTIVE)
                .values(status=ConnectedAppGrantStatus.REVOKED)
                .returning(ConnectedAppCredential.grant_id, ConnectedAppCredential.user_id)
            )
        ).one_or_none()
        if revoked is None:
            return False
        grant_id, user_id = revoked
        other_device = exists().where(
            ConnectedAppCredential.grant_id == grant_id, _CREDENTIAL_IS_ACTIVE
        )
        await _revoke_and_report(
            session,
            ConnectedAppRevokeReason.CLIENT,
            _live(),
            ConnectedAppGrant.id == grant_id,
            not_(other_device),
        )
    log.audit("connected app credential revoked", actor=user_id, resource=credential_id)
    return True


async def get_active_grant(grant_id: str) -> ConnectedAppGrant | None:
    """Read a grant fresh from its row on every call; None once it is not live or unknown."""
    async with get_db_session() as session:
        return (
            await session.execute(
                select(ConnectedAppGrant).where(ConnectedAppGrant.id == grant_id, _live())
            )
        ).scalar_one_or_none()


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
    """Drop write from one of the user's live grants and every device under it; the app's next request sees it.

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
            # Every device too, so a later write consent on one cannot hand write back to another.
            await session.execute(
                update(ConnectedAppCredential)
                .where(ConnectedAppCredential.grant_id == grant_id)
                .values(scopes=[ConnectedAppScope.READ])
            )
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
