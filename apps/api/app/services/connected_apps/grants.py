"""The grant lifecycle of connected apps: consent, per-device credentials, rotation, revocation and listing."""

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, SecretStr

from app.constants.connected_apps import (
    CONNECTED_APP_GRANT_IDLE_EXPIRY,
    CONNECTED_APP_REFRESH_RETRY_PREFIX,
)
from app.db.repositories.connected_app_clients import connected_app_client_repository
from app.db.repositories.connected_app_credentials import connected_app_credential_repository
from app.db.repositories.connected_app_grants import connected_app_grant_repository
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.connected_app_models import (
    ConnectedAppAccess,
    ConnectedAppClientDocument,
    ConnectedAppCredentialDocument,
    ConnectedAppGrantDocument,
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
from shared.py.ids import new_object_id
from shared.py.wide_events import log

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


def _idle_since(now: datetime) -> datetime:
    return now - CONNECTED_APP_GRANT_IDLE_EXPIRY


@dataclass(frozen=True, slots=True)
class GrantedApp:
    """A live grant with the app it was given to: what Settings lists, narrows and disconnects."""

    grant: ConnectedAppGrantDocument
    client: ConnectedAppClientDocument


@dataclass(frozen=True, slots=True)
class HeldCredential:
    """One device's credential with the grant it sits under."""

    credential: ConnectedAppCredentialDocument
    grant: ConnectedAppGrantDocument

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


def _report_revoked(revoked: Iterable[ConnectedAppGrantDocument]) -> None:
    ended = list(revoked)

    async def report() -> None:
        for grant in ended:
            reason = grant.revoke_reason
            log.audit(
                "connected app grant revoked", actor=grant.user_id, resource=grant.id, reason=reason
            )
            if reason is not None:
                capture(UserId(grant.user_id), ConnectedAppRevoked(reason=reason.value))
        for grant in ended:
            for hook in _grant_ended:
                await hook(grant.id, grant.user_id)

    if ended:
        current_unit().after_commit(report)


@unit_of_work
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
    _report_revoked(
        await connected_app_grant_repository.revoke_idle_for_app(
            user_id, client_id, seen_before=_idle_since(now), at=now
        )
    )
    held = await connected_app_grant_repository.active_for_app_locked(user_id, client_id)
    grant, inserted = await connected_app_grant_repository.upsert_active(
        ConnectedAppGrantDocument(
            id=new_object_id(),
            user_id=user_id,
            client_id=client_id,
            scopes=ConnectedAppScope.granted_by({*consented, *(held.scopes if held else [])}),
            last_seen_at=now,
        )
    )
    credential = await connected_app_credential_repository.create(
        ConnectedAppCredentialDocument(
            grant_id=grant.id,
            user_id=user_id,
            scopes=consented,
            refresh_token_hash=hash_refresh_token(refresh_token),
            last_seen_at=now,
        )
    )
    access = ConnectedAppAccess.of(consented)

    async def report() -> None:
        log.audit(
            "connected app authorized",
            actor=user_id,
            resource=grant.id,
            client_id=client_id,
            access=access.value,
            reauthorized=not inserted,
        )
        capture(
            UserId(user_id),
            ConnectedAppAuthorized(
                registration=registration, access=access.value, reauthorized=not inserted
            ),
        )

    current_unit().after_commit(report)
    log.set(
        connected_app={
            "operation": "authorize",
            "grant_id": grant.id,
            "credential_id": credential.id,
        }
    )
    return IssuedGrant(
        grant_id=grant.id, credential_id=credential.id, refresh_token=SecretStr(refresh_token)
    )


async def rotate(refresh_token: str) -> RotatedCredential:
    """Exchange one device's refresh token for its replacement; a replay ends the whole grant.

    Raises InvalidRefreshToken for an unknown or replayed token and CredentialRevoked for a
    revoked credential or a revoked or idle grant. RetryRecordNotStored leaves the credential
    and token untouched, so it is a temporary failure to retry, never an invalid token.
    """
    if await _record_grant_use(refresh_token):
        raise CredentialRevoked
    return await rotate_refresh_credential(
        connected_app_credential_repository,
        refresh_token,
        retry_prefix=CONNECTED_APP_REFRESH_RETRY_PREFIX,
        on_replay=_revoke_replayed,
    )


@unit_of_work
async def _record_grant_use(refresh_token: str) -> bool:
    """Record a use of the token's live grant; True when the grant has ended (an idle one is revoked as IDLE).

    The touch commits before the rotation, so a refresh the rotation then refuses still counts as a use.
    """
    token_hash = hash_refresh_token(refresh_token)
    credential = await connected_app_credential_repository.find_by_refresh_hash(
        token_hash
    ) or await connected_app_credential_repository.find_by_previous_hash(token_hash)
    if credential is None:
        return False
    grant = await connected_app_grant_repository.get_any(credential.grant_id)
    if grant is None or not grant.is_active:
        return True
    now = datetime.now(UTC)
    idle = await connected_app_grant_repository.revoke_if_idle(
        grant.id, seen_before=_idle_since(now), at=now
    )
    if idle is not None:
        _report_revoked([idle])
        return True
    if credential.is_active:
        await connected_app_grant_repository.touch(grant.id, now)
    return False


@unit_of_work
async def _revoke_replayed(credential: ConnectedAppCredentialDocument) -> None:
    log.warning(
        "[connected_apps] refresh token reuse detected, revoking the grant",
        grant_id=credential.grant_id,
        credential_id=credential.id,
    )
    revoked = await connected_app_grant_repository.revoke_on_replay(
        credential.grant_id, at=datetime.now(UTC)
    )
    _report_revoked([] if revoked is None else [revoked])


@unit_of_work
async def revoke_grant(user_id: str, grant_id: str) -> bool:
    """Disconnect one of a user's apps; False when they hold no such live grant."""
    now = datetime.now(UTC)
    revoked = await connected_app_grant_repository.revoke_live(
        grant_id,
        reason=ConnectedAppRevokeReason.USER,
        seen_since=_idle_since(now),
        at=now,
        user_id=user_id,
    )
    _report_revoked([] if revoked is None else [revoked])
    return revoked is not None


@unit_of_work
async def revoke_all_for_removed_member(user_id: str) -> int:
    """Disconnect every app of a member removed from a self-host instance; returns how many.

    A grant already idle past CONNECTED_APP_GRANT_IDLE_EXPIRY is left to expire as idle.
    """
    now = datetime.now(UTC)
    revoked = await connected_app_grant_repository.revoke_seen_since(
        user_id,
        seen_since=_idle_since(now),
        reason=ConnectedAppRevokeReason.MEMBER_REMOVED,
        at=now,
    )
    _report_revoked(revoked)
    return len(revoked)


async def credential_for_refresh_token(refresh_token: str) -> HeldCredential | None:
    """Find the ACTIVE credential of an ACTIVE grant whose current or previous refresh hash matches; read-only.

    The previous hash counts on purpose: the library loads a token before it exchanges it, and
    a load that dropped a replayed token would answer invalid_grant without reaching rotate(),
    where reuse revokes the grant. ACTIVE rather than live for the same reason, so an idle grant
    reaches rotate() and is recorded as revoked for IDLE.
    """
    token_hash = hash_refresh_token(refresh_token)
    credential = await connected_app_credential_repository.find_by_refresh_hash(
        token_hash
    ) or await connected_app_credential_repository.find_by_previous_hash(token_hash)
    if credential is None or not credential.is_active:
        return None
    grant = await connected_app_grant_repository.get_any(credential.grant_id)
    if grant is None or not grant.is_active:
        return None
    return HeldCredential(credential=credential, grant=grant)


async def live_credential(grant_id: str, credential_id: str) -> HeldCredential | None:
    """Read a device's credential and its grant fresh; None unless both are still live."""
    credential = await connected_app_credential_repository.get(credential_id)
    if credential is None or credential.grant_id != grant_id or not credential.is_active:
        return None
    live = await connected_app_grant_repository.live_for_user(
        credential.user_id, seen_since=_idle_since(datetime.now(UTC)), grant_id=grant_id
    )
    return HeldCredential(credential=credential, grant=live[0]) if live else None


@unit_of_work
async def revoke_credential_by_app(credential_id: str) -> bool:
    """End one device's credential because its app revoked the refresh token; False when it was not active.

    The grant ends with its last active credential, as the client's doing, while it is live; an
    idle grant is left to expire as idle. The grant is locked first, as consent and narrowing lock it.
    """
    held = await connected_app_credential_repository.get(credential_id)
    if held is None:
        return False
    await connected_app_grant_repository.lock(held.grant_id)
    revoked = await connected_app_credential_repository.revoke(credential_id)
    if revoked is None:
        return False
    if not await connected_app_credential_repository.has_active_under(revoked.grant_id):
        now = datetime.now(UTC)
        ended = await connected_app_grant_repository.revoke_live(
            revoked.grant_id,
            reason=ConnectedAppRevokeReason.CLIENT,
            seen_since=_idle_since(now),
            at=now,
        )
        _report_revoked([] if ended is None else [ended])
    log.audit("connected app credential revoked", actor=revoked.user_id, resource=credential_id)
    return True


async def live_grant_for_app(user_id: str, client_id: str) -> ConnectedAppGrantDocument | None:
    """Find the user's live grant to one app, if any."""
    live = await connected_app_grant_repository.live_for_user(
        user_id, seen_since=_idle_since(datetime.now(UTC)), client_id=client_id
    )
    return live[0] if live else None


async def _with_clients(grants: list[ConnectedAppGrantDocument]) -> list[GrantedApp]:
    granted: list[GrantedApp] = []
    for grant in grants:
        client = await connected_app_client_repository.get(grant.client_id)
        if client is not None:
            granted.append(GrantedApp(grant=grant, client=client))
    return granted


@unit_of_work
async def narrow_to_read(user_id: str, grant_id: str) -> GrantedApp | None:
    """Drop write from one of the user's live grants and every device under it; the app's next request sees it.

    Idempotent: a read-only grant stays read-only and is still returned. None when the grant
    is not the user's or not live.
    """
    live = await _with_clients(
        await connected_app_grant_repository.live_for_user(
            user_id, seen_since=_idle_since(datetime.now(UTC)), grant_id=grant_id
        )
    )
    if not live:
        return None
    found = live[0]
    if ConnectedAppScope.WRITE not in found.grant.scopes:
        # Narrowing again finishes a hook that failed the last time.
        current_unit().after_commit(lambda: _run_narrowed_hooks(grant_id, user_id))
        return found
    read_only = [ConnectedAppScope.READ]
    narrowed = await connected_app_grant_repository.set_scopes(grant_id, read_only)
    if narrowed is None:
        return None
    # Every device too, so a later write consent on one cannot hand write back to another.
    await connected_app_credential_repository.narrow_all_under(grant_id, read_only)
    registration: ConnectedAppRegistrationName = found.client.registration.value

    async def report() -> None:
        log.audit("connected app grant narrowed", actor=user_id, resource=grant_id)
        capture(UserId(user_id), ConnectedAppAccessNarrowed(registration=registration))
        await _run_narrowed_hooks(grant_id, user_id)

    current_unit().after_commit(report)
    return GrantedApp(grant=narrowed, client=found.client)


async def _run_narrowed_hooks(grant_id: str, user_id: str) -> None:
    for hook in _grant_narrowed:
        await hook(grant_id, user_id)


async def get_active_grant(grant_id: str) -> ConnectedAppGrantDocument | None:
    """Read a grant fresh from its row on every call; None once it is not live or unknown."""
    grant = await connected_app_grant_repository.get_any(grant_id)
    if grant is None or not grant.is_active:
        return None
    return grant if grant.last_seen_at >= _idle_since(datetime.now(UTC)) else None


async def list_connected_apps(user_id: str) -> list[GrantedApp]:
    """List the user's live grants with their apps, newest first."""
    return await _with_clients(
        await connected_app_grant_repository.live_for_user(
            user_id, seen_since=_idle_since(datetime.now(UTC))
        )
    )
