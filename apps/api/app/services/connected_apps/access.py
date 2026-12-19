"""Opaque one-hour access tokens, and the one function that turns a bearer into a principal."""

from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import secrets

from pydantic import BaseModel, ConfigDict, SecretStr

from app.constants.connected_apps import (
    CONNECTED_APP_ACCESS_PREFIX,
    CONNECTED_APP_ACCESS_TOKEN_TTL,
    CONNECTED_APP_SECRET_BYTES,
)
from app.db.redis import redis_cache
from app.db.repositories.users import user_repository
from app.models.connected_app_models import (
    ConnectedAppAccess,
    ConnectedAppGrantDocument,
    ConnectedAppScope,
)
from app.models.user_models import UserDocument
from app.services.connected_apps import grants


@dataclass(frozen=True)
class ConnectedAppPrincipal:
    """Who is calling /mcp on a user's behalf and what the call may do; the tool track's one import."""

    grant_id: str
    user_id: str
    client_id: str
    #: The grant's live scopes capped by the device's and the token's ceilings; write implies read already applied.
    scopes: frozenset[ConnectedAppScope]


@dataclass(frozen=True, slots=True)
class ConnectedAppCaller:
    """A resolved bearer: the principal and the user document the request runs as."""

    principal: ConnectedAppPrincipal
    user: UserDocument


def new_secret() -> str:
    """Mint an unguessable connected-app credential: a consent request id, a code or an access token."""
    return secrets.token_urlsafe(CONNECTED_APP_SECRET_BYTES)


class AccessTokenRecord(BaseModel):
    """Redis value under the token's digest: which grant and device, and the most the token itself may do."""

    model_config = ConfigDict(frozen=True)

    grant_id: str
    credential_id: str
    client_id: str
    ceiling: ConnectedAppAccess
    expires_at: int


class MintedAccessToken(BaseModel):
    model_config = ConfigDict(frozen=True)

    token: SecretStr
    expires_in: int


async def mint_access_token(
    grant_id: str, credential_id: str, client_id: str, ceiling: ConnectedAppAccess
) -> MintedAccessToken:
    """Mint a token for CONNECTED_APP_ACCESS_TOKEN_TTL; nothing but Redis remembers it."""
    token = new_secret()
    expires_in = int(CONNECTED_APP_ACCESS_TOKEN_TTL.total_seconds())
    record = AccessTokenRecord(
        grant_id=grant_id,
        credential_id=credential_id,
        client_id=client_id,
        ceiling=ceiling,
        expires_at=int(datetime.now(UTC).timestamp()) + expires_in,
    )
    await redis_cache.client.setex(_key(token), expires_in, record.model_dump_json())
    return MintedAccessToken(token=SecretStr(token), expires_in=expires_in)


async def load_access_token(token: str) -> AccessTokenRecord | None:
    """Read a token's record, or None once expired or forgotten; does not read the grant or device."""
    raw = await redis_cache.client.get(_key(token))
    return None if raw is None else AccessTokenRecord.model_validate_json(raw)


async def forget_access_token(token: str) -> None:
    """Delete one token's record (RFC 7009 revocation of an access token)."""
    await redis_cache.client.delete(_key(token))


async def resolve_access(token: str) -> ConnectedAppCaller | None:
    """Turn a bearer into its caller, or None for an unknown, expired, revoked or idle token.

    Reads the token record, the grant, the device's credential and the user fresh on every call,
    so a Settings narrowing or disconnect, or the app revoking that device, lands on the app's
    next request. A store failure raises; only token facts produce None.
    """
    record = await load_access_token(token)
    if record is None:
        return None
    held = await grants.live_credential(record.grant_id, record.credential_id)
    if held is None or held.grant.client_id != record.client_id:
        return None
    grant = held.grant
    user = await user_repository.get(grant.user_id)
    if user is None:
        return None
    effective = held.access.capped_by(record.ceiling)
    return ConnectedAppCaller(
        principal=ConnectedAppPrincipal(
            grant_id=grant.id,
            user_id=grant.user_id,
            client_id=grant.client_id,
            scopes=frozenset(effective.scopes),
        ),
        user=user,
    )


async def live_ask_grant(grant_id: str, user_id: str | None) -> ConnectedAppGrantDocument | None:
    """Return the user's grant a run answering its app's ask acts under, read fresh; None once revoked, idle or read-only."""
    grant = await grants.get_active_grant(grant_id)
    if grant is None or grant.user_id != user_id:
        return None
    return grant if ConnectedAppAccess.of(grant.scopes).can_write else None


def _key(token: str) -> str:
    return f"{CONNECTED_APP_ACCESS_PREFIX}{hashlib.sha256(token.encode()).hexdigest()}"
