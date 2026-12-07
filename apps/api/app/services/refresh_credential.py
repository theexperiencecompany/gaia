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


class RetryRecordNotStored(Exception):
    """Redis did not store the rotation's retry record, so the rotation was abandoned and the token still works."""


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


async def _replacement_already_issued(
    session: AsyncSession, model: type[CredentialT], retry_key: str
) -> RotatedCredential | None:
    retry = await redis_cache.get(retry_key, RotatedCredential)
    if retry is None:
        return None
    holder = await session.get(model, retry.credential_id)
    if holder is None or not holder.is_active:
        raise CredentialRevoked
    return retry


async def rotate_refresh_credential(
    model: type[CredentialT],
    refresh_token: str,
    on_replay: Callable[[AsyncSession, CredentialT], Awaitable[None]],
) -> RotatedCredential:
    """Exchange a refresh token for its replacement.

    A concurrent or lost-response retry within REFRESH_TOKEN_RETRY_GRACE_SECONDS gets the
    same replacement; a replayed, already-rotated token past the grace has on_replay revoke
    the credential. Raises RetryRecordNotStored before committing when Redis cannot hold the
    retry record, since a retry would otherwise read its absence as a replay.
    """
    token_hash = hash_refresh_token(refresh_token)
    retry_key = _refresh_retry_key(model, token_hash)

    async with get_db_session() as session:
        current = (
            await session.execute(
                select(model).where(model.refresh_token_hash == token_hash).with_for_update()
            )
        ).scalar_one_or_none()

        if current is None:
            retry = await _replacement_already_issued(session, model, retry_key)
            if retry is not None:
                return retry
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
        rotated = RotatedCredential(
            credential_id=current.id, user_id=current.user_id, refresh_token=new_token
        )
        if not await redis_cache.set(retry_key, rotated, ttl=REFRESH_TOKEN_RETRY_GRACE_SECONDS):
            raise RetryRecordNotStored
        await session.commit()

    return rotated
