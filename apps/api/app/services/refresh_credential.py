"""Rotate a refresh credential, revoking it on replay and tolerating a lost or concurrent response.

The policy lives here; each host (bridge devices, connected-app grants) supplies a store of its
own table that implements RefreshCredentialStore, and its own teardown for a replayed credential.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
import hashlib
import secrets
from typing import Protocol, TypeVar

from pydantic import BaseModel, ConfigDict
from redis.exceptions import RedisError, WatchError

from app.constants.refresh_credential import (
    REFRESH_TOKEN_BYTES,
    REFRESH_TOKEN_RETRY_GRACE_SECONDS,
)
from app.db.redis import redis_cache
from app.db.unit_of_work import AfterCommitError, unit_of_work
from shared.py.wide_events import log


class RefreshCredentialRecord(Protocol):
    """What the rotation reads of a stored credential."""

    @property
    def id(self) -> str: ...

    @property
    def user_id(self) -> str: ...

    @property
    def is_active(self) -> bool: ...


CredentialT = TypeVar("CredentialT", bound=RefreshCredentialRecord)
CredentialT_co = TypeVar("CredentialT_co", bound=RefreshCredentialRecord, covariant=True)


class RefreshCredentialStore(Protocol[CredentialT_co]):
    """The finders a host's repository gives the rotation; hashes are SHA-256 hex, never tokens."""

    async def get(self, credential_id: str, /) -> CredentialT_co | None: ...

    async def rotate(
        self, current_hash: str, new_hash: str, *, at: datetime
    ) -> CredentialT_co | None:
        """Move an active credential from current_hash to new_hash in one guarded write; None when none qualified."""
        ...

    async def find_by_refresh_hash(self, token_hash: str) -> CredentialT_co | None: ...

    async def find_by_previous_hash(self, token_hash: str) -> CredentialT_co | None: ...


class InvalidRefreshToken(Exception):
    """The token matches no credential, or it is a replay of an already-rotated one."""


class CredentialRevoked(Exception):
    """The credential behind the token has been revoked."""


class RetryRecordNotStored(Exception):
    """Redis could not hold or read the rotation's retry record, so nothing rotated and the token still works."""


class RotatedCredential(BaseModel):
    """A rotation's outcome, which a lost-response or concurrent retry is handed again."""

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


class _RetryRecord(BaseModel):
    """The retry record's Redis wire shape, which pods of the previous release read and write too."""

    model_config = ConfigDict(frozen=True)

    device_id: str
    user_id: str
    new_token: str


def _wire(rotated: RotatedCredential) -> str:
    return _RetryRecord(
        device_id=rotated.credential_id, user_id=rotated.user_id, new_token=rotated.refresh_token
    ).model_dump_json()


async def _store_retry_record(retry_key: str, rotated: RotatedCredential) -> None:
    try:
        await redis_cache.client.set(
            retry_key, _wire(rotated), ex=REFRESH_TOKEN_RETRY_GRACE_SECONDS
        )
    except RedisError as error:
        raise RetryRecordNotStored from error


async def _withdraw_retry_record(retry_key: str, new_token: str) -> None:
    """Delete the retry record of a rotation that did not commit, unless another rotation's record replaced it."""
    try:
        async with redis_cache.client.pipeline() as pipe:
            await pipe.watch(retry_key)
            stored = await pipe.get(retry_key)
            if stored is None or _RetryRecord.model_validate_json(stored).new_token != new_token:
                return
            pipe.multi()
            pipe.delete(retry_key)
            await pipe.execute()
    except WatchError:
        return
    except RedisError as error:
        # The record expires with the grace window; the rotation's own failure is what the caller sees.
        log.warning(
            "refresh_retry_record_not_withdrawn",
            error_type=type(error).__name__,
            error=str(error),
        )


async def _read_retry_record(retry_key: str) -> RotatedCredential | None:
    try:
        stored = await redis_cache.client.get(retry_key)
    except RedisError as error:
        raise RetryRecordNotStored from error
    if stored is None:
        return None
    record = _RetryRecord.model_validate_json(stored)
    return RotatedCredential(
        credential_id=record.device_id, user_id=record.user_id, refresh_token=record.new_token
    )


@unit_of_work
async def _rotate_current(
    store: RefreshCredentialStore[CredentialT], token_hash: str, retry_key: str, new_token: str
) -> RotatedCredential | None:
    """Rotate the credential whose current hash this is; the retry record is stored before the commit."""
    rotated = await store.rotate(token_hash, hash_refresh_token(new_token), at=datetime.now(UTC))
    if rotated is None:
        return None
    replacement = RotatedCredential(
        credential_id=rotated.id, user_id=rotated.user_id, refresh_token=new_token
    )
    await _store_retry_record(retry_key, replacement)
    return replacement


async def rotate_refresh_credential(
    store: RefreshCredentialStore[CredentialT],
    refresh_token: str,
    *,
    retry_prefix: str,
    on_replay: Callable[[CredentialT], Awaitable[None]],
) -> RotatedCredential:
    """Exchange a refresh token for its replacement.

    A concurrent or lost-response retry within REFRESH_TOKEN_RETRY_GRACE_SECONDS gets the same
    replacement; a replayed, already-rotated token past it has on_replay revoke the credential.
    Raises RetryRecordNotStored, with nothing rotated, when Redis cannot hold or read the record.
    """
    token_hash = hash_refresh_token(refresh_token)
    retry_key = f"{retry_prefix}{token_hash}"

    new_token = generate_refresh_token()
    try:
        rotated = await _rotate_current(store, token_hash, retry_key, new_token)
    except AfterCommitError:
        raise
    except Exception:
        await _withdraw_retry_record(retry_key, new_token)
        raise
    if rotated is not None:
        return rotated

    retry = await _read_retry_record(retry_key)
    if retry is not None:
        holder = await store.get(retry.credential_id)
        if holder is None or not holder.is_active:
            raise CredentialRevoked
        return retry

    if await store.find_by_refresh_hash(token_hash) is not None:
        raise CredentialRevoked
    replayed = await store.find_by_previous_hash(token_hash)
    if replayed is not None and replayed.is_active:
        await on_replay(replayed)
    raise InvalidRefreshToken
