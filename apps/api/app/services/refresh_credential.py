"""Rotate a refresh credential, revoking it on replay and tolerating a lost response."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
import hashlib
import secrets
from typing import TypeVar

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants.refresh_credential import (
    REFRESH_TOKEN_BYTES,
    REFRESH_TOKEN_RETRY_GRACE_SECONDS,
)
from app.db.postgresql import get_db_session
from app.db.redis import redis_cache
from app.models.refresh_credential import RefreshCredentialMixin

CredentialT = TypeVar("CredentialT", bound=RefreshCredentialMixin)


class InvalidRefreshToken(Exception):
    """The token matches no credential, or it is a replay of an already-rotated one."""


class CredentialRevoked(Exception):
    """The credential behind the token has been revoked."""


class RotatedCredential(BaseModel):
    """A rotation's outcome, which a lost-response retry is handed again."""

    model_config = ConfigDict(frozen=True)

    credential_id: str
    user_id: str
    refresh_token: str


def hash_refresh_token(token: str) -> str:
    """SHA-256 of a refresh credential, which is what we persist and never the plaintext."""
    return hashlib.sha256(token.encode()).hexdigest()


def generate_refresh_token() -> str:
    """Mint a fresh opaque refresh credential."""
    return secrets.token_urlsafe(REFRESH_TOKEN_BYTES)


def _refresh_retry_key(model: type[RefreshCredentialMixin], token_hash: str) -> str:
    return f"{model.refresh_retry_prefix}{token_hash}"


async def _require_active(model: type[CredentialT], credential_id: str) -> None:
    async with get_db_session() as session:
        credential = (
            await session.execute(select(model).where(model.id == credential_id))
        ).scalar_one_or_none()
    if credential is None or not credential.is_active:
        raise CredentialRevoked


async def rotate_refresh_credential(
    model: type[CredentialT],
    refresh_token: str,
    on_replay: Callable[[AsyncSession, CredentialT], Awaitable[None]],
) -> RotatedCredential:
    """Exchange a refresh token for its replacement.

    A replayed, already-rotated token has on_replay revoke the credential and is rejected.
    A retry within REFRESH_TOKEN_RETRY_GRACE_SECONDS of the rotation gets the same replacement.
    """
    token_hash = hash_refresh_token(refresh_token)

    retry = await redis_cache.get(_refresh_retry_key(model, token_hash), RotatedCredential)
    if retry is not None:
        await _require_active(model, retry.credential_id)
        return retry

    async with get_db_session() as session:
        current = (
            await session.execute(select(model).where(model.refresh_token_hash == token_hash))
        ).scalar_one_or_none()

        if current is None:
            replayed = (
                await session.execute(
                    select(model).where(model.previous_refresh_token_hash == token_hash)
                )
            ).scalar_one_or_none()
            if replayed is not None and replayed.is_active:
                await on_replay(session, replayed)
            raise InvalidRefreshToken

        if not current.is_active:
            raise CredentialRevoked

        new_token = generate_refresh_token()
        current.previous_refresh_token_hash = current.refresh_token_hash
        current.refresh_token_hash = hash_refresh_token(new_token)
        current.last_seen_at = datetime.now(UTC)
        # commit expires the instance, so read the identifiers while it is loaded.
        credential_id, user_id = current.id, current.user_id
        await session.commit()

    rotated = RotatedCredential(
        credential_id=credential_id, user_id=user_id, refresh_token=new_token
    )
    await redis_cache.set(
        _refresh_retry_key(model, token_hash), rotated, ttl=REFRESH_TOKEN_RETRY_GRACE_SECONDS
    )
    return rotated
