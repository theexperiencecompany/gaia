"""The rotating refresh credential policy shared by devices and connected-app grants."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from enum import StrEnum
import hashlib
from unittest.mock import AsyncMock, patch

import fakeredis.aioredis
from pydantic import BaseModel
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.ext.asyncio import AsyncTransaction

from app.constants.refresh_credential import REFRESH_TOKEN_BYTES, REFRESH_TOKEN_RETRY_GRACE_SECONDS
from app.db.redis import get_cache, serialize_any
from app.db.unit_of_work import AfterCommitError, UnitOfWork
from app.services import refresh_credential
from app.services.refresh_credential import (
    CredentialRevoked,
    InvalidRefreshToken,
    RetryRecordNotStored,
    RotatedCredential,
    generate_refresh_token,
    hash_refresh_token,
    rotate_refresh_credential,
)
from tests.refresh_credential_fakes import InMemoryCredentialStore

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("fake_redis")]

_PREFIX = "test:refreshretry:"


class _Status(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"


class _Credential(BaseModel):
    id: str
    user_id: str
    status: _Status = _Status.ACTIVE
    refresh_token_hash: str
    previous_refresh_token_hash: str | None = None
    last_seen_at: datetime | None = None

    @property
    def is_active(self) -> bool:
        return self.status == _Status.ACTIVE


def _credential(credential_id: str, token: str, status: _Status = _Status.ACTIVE) -> _Credential:
    return _Credential(
        id=credential_id,
        user_id=f"user-of-{credential_id}",
        status=status,
        refresh_token_hash=hash_refresh_token(token),
    )


class _Revoker:
    """Stands in for a host's on-replay teardown; records what it was asked to revoke."""

    def __init__(self, store: InMemoryCredentialStore[_Credential]) -> None:
        self.store = store
        self.revoked_ids: list[str] = []

    async def __call__(self, credential: _Credential) -> None:
        self.revoked_ids.append(credential.id)
        self.store.rows[credential.id] = credential.model_copy(update={"status": _Status.REVOKED})


def _store(*credentials: _Credential) -> tuple[InMemoryCredentialStore[_Credential], _Revoker]:
    store = InMemoryCredentialStore(*credentials)
    return store, _Revoker(store)


async def _rotate(
    store: InMemoryCredentialStore[_Credential], token: str, revoker: _Revoker
) -> RotatedCredential:
    return await rotate_refresh_credential(store, token, retry_prefix=_PREFIX, on_replay=revoker)


def _revoke(store: InMemoryCredentialStore[_Credential], credential_id: str) -> None:
    store.rows[credential_id] = store.rows[credential_id].model_copy(
        update={"status": _Status.REVOKED}
    )


class TestTokens:
    def test_hash_is_the_sha256_hex_of_the_token(self) -> None:
        assert hash_refresh_token("abc") == hashlib.sha256(b"abc").hexdigest()

    def test_generated_tokens_are_unique_and_carry_the_configured_entropy(self) -> None:
        first, second = generate_refresh_token(), generate_refresh_token()

        assert first != second
        assert len(first) == len(second) == -(-REFRESH_TOKEN_BYTES * 4 // 3)

    def test_the_entropy_comes_from_the_constant(self) -> None:
        with patch.object(refresh_credential, "REFRESH_TOKEN_BYTES", 12):
            assert len(generate_refresh_token()) == 16


class TestRotation:
    async def test_a_rotation_swaps_the_hashes_and_stamps_last_seen_in_utc(self) -> None:
        store, revoker = _store(_credential("c1", "old"), _credential("decoy", "decoy-token"))
        before = datetime.now(UTC)

        rotated = await _rotate(store, "old", revoker)

        assert (rotated.credential_id, rotated.user_id) == ("c1", "user-of-c1")
        row = store.rows["c1"]
        assert row.refresh_token_hash == hash_refresh_token(rotated.refresh_token)
        assert row.previous_refresh_token_hash == hash_refresh_token("old")
        assert row.last_seen_at is not None and row.last_seen_at.tzinfo == UTC
        assert before <= row.last_seen_at <= datetime.now(UTC)
        assert store.rows["decoy"] == _credential("decoy", "decoy-token")

    async def test_a_rotation_records_its_replacement_for_the_grace_window(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        store, revoker = _store(_credential("c1", "old"))

        await _rotate(store, "old", revoker)

        key = f"{_PREFIX}{hash_refresh_token('old')}"
        assert await fake_redis.keys("*") == [key]
        assert 0 < await fake_redis.ttl(key) <= REFRESH_TOKEN_RETRY_GRACE_SECONDS

    async def test_a_retry_inside_the_grace_window_gets_the_same_replacement(self) -> None:
        store, revoker = _store(_credential("c1", "old"))

        first = await _rotate(store, "old", revoker)
        retried = await _rotate(store, "old", revoker)

        assert retried == first
        assert store.rows["c1"].refresh_token_hash == hash_refresh_token(first.refresh_token)
        assert revoker.revoked_ids == []

    async def test_a_retry_for_a_credential_revoked_inside_the_window_is_rejected(self) -> None:
        store, revoker = _store(_credential("c1", "old"))
        await _rotate(store, "old", revoker)
        _revoke(store, "c1")

        with pytest.raises(CredentialRevoked):
            await _rotate(store, "old", revoker)

    async def test_a_retry_for_a_credential_deleted_inside_the_window_is_rejected(self) -> None:
        store, revoker = _store(_credential("c1", "old"))
        await _rotate(store, "old", revoker)
        del store.rows["c1"]

        with pytest.raises(CredentialRevoked):
            await _rotate(store, "old", revoker)

    async def test_an_unknown_token_is_rejected_without_revoking_anything(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        store, revoker = _store(_credential("c1", "old"))

        with pytest.raises(InvalidRefreshToken):
            await _rotate(store, "never-issued", revoker)

        assert revoker.revoked_ids == []
        assert await fake_redis.keys("*") == []
        assert store.rows["c1"] == _credential("c1", "old")

    async def test_replaying_a_rotated_token_after_the_window_revokes_the_credential(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        store, revoker = _store(_credential("c1", "old"), _credential("decoy", "decoy-token"))
        rotated = await _rotate(store, "old", revoker)
        await fake_redis.flushall()

        with pytest.raises(InvalidRefreshToken):
            await _rotate(store, "old", revoker)

        assert revoker.revoked_ids == ["c1"]
        assert store.rows["decoy"].is_active
        with pytest.raises(CredentialRevoked):
            await _rotate(store, rotated.refresh_token, revoker)

    async def test_replaying_a_token_of_an_already_revoked_credential_does_not_revoke_again(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        store, revoker = _store(_credential("c1", "old"))
        await _rotate(store, "old", revoker)
        _revoke(store, "c1")
        await fake_redis.flushall()

        with pytest.raises(InvalidRefreshToken):
            await _rotate(store, "old", revoker)

        assert revoker.revoked_ids == []

    async def test_a_revoked_credential_cannot_rotate(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        store, revoker = _store(_credential("c1", "old", status=_Status.REVOKED))

        with pytest.raises(CredentialRevoked):
            await _rotate(store, "old", revoker)

        assert store.rows["c1"].refresh_token_hash == hash_refresh_token("old")
        assert await fake_redis.keys("*") == []

    async def test_a_retry_record_of_a_rotation_that_never_committed_does_not_shadow_the_token(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        store, revoker = _store(_credential("c1", "old"))
        ghost = {"device_id": "c1", "user_id": "user-of-c1", "new_token": "ghost"}
        await fake_redis.set(f"{_PREFIX}{hash_refresh_token('old')}", serialize_any(ghost))

        rotated = await _rotate(store, "old", revoker)

        assert rotated.refresh_token != "ghost"
        assert store.rows["c1"].refresh_token_hash == hash_refresh_token(rotated.refresh_token)
        with pytest.raises(InvalidRefreshToken):
            await _rotate(store, "ghost", revoker)
        assert revoker.revoked_ids == []


class TestRedisOutage:
    async def test_a_rotation_whose_retry_record_was_not_stored_leaves_the_token_working(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        store, revoker = _store(_credential("c1", "old"))

        with (
            patch.object(fake_redis, "set", AsyncMock(side_effect=RedisConnectionError("down"))),
            pytest.raises(RetryRecordNotStored),
        ):
            await _rotate(store, "old", revoker)

        assert store.rows["c1"] == _credential("c1", "old")
        rotated = await _rotate(store, "old", revoker)
        assert store.rows["c1"].refresh_token_hash == hash_refresh_token(rotated.refresh_token)

    async def test_an_unreadable_retry_record_is_not_taken_for_a_replay(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        store, revoker = _store(_credential("c1", "old"))
        rotated = await _rotate(store, "old", revoker)

        with (
            patch.object(fake_redis, "get", AsyncMock(side_effect=RedisConnectionError("down"))),
            pytest.raises(RetryRecordNotStored),
        ):
            await _rotate(store, "old", revoker)

        assert revoker.revoked_ids == []
        assert store.rows["c1"].refresh_token_hash == hash_refresh_token(rotated.refresh_token)


class TestRetryRecordWireShape:
    """Pods on the previous release share these records during a rolling deploy."""

    async def test_a_record_written_by_the_previous_release_is_handed_back_on_retry(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        store, revoker = _store(_credential("c1", "new"))
        previous_release_record = {"device_id": "c1", "user_id": "user-of-c1", "new_token": "new"}
        await fake_redis.set(
            f"{_PREFIX}{hash_refresh_token('old')}", serialize_any(previous_release_record)
        )

        retried = await _rotate(store, "old", revoker)

        assert retried == RotatedCredential(
            credential_id="c1", user_id="user-of-c1", refresh_token="new"
        )
        assert revoker.revoked_ids == []

    async def test_a_record_this_release_writes_is_read_by_the_previous_release(self) -> None:
        store, revoker = _store(_credential("c1", "old"))

        rotated = await _rotate(store, "old", revoker)

        assert await get_cache(f"{_PREFIX}{hash_refresh_token('old')}") == {
            "device_id": "c1",
            "user_id": "user-of-c1",
            "new_token": rotated.refresh_token,
        }


class _CommitLost(Exception):
    pass


def _failing_commit(before_raising: Callable[[], Awaitable[None]] | None = None):
    """Make every unit's commit fail, after an optional side step; rollbacks run as usual."""
    finish = UnitOfWork._finish

    async def finish_or_fail(
        unit: UnitOfWork, end: Callable[[AsyncTransaction], Awaitable[None]]
    ) -> None:
        if end is not AsyncTransaction.commit:
            await finish(unit, end)
            return
        if before_raising is not None:
            await before_raising()
        raise _CommitLost

    return patch.object(UnitOfWork, "_finish", finish_or_fail)


class TestCommitFailure:
    async def test_a_rotation_whose_commit_failed_leaves_no_retry_record(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        store, revoker = _store(_credential("c1", "old"))

        with _failing_commit(), pytest.raises(_CommitLost):
            await _rotate(store, "old", revoker)

        assert await fake_redis.keys("*") == []
        assert store.rows["c1"] == _credential("c1", "old")

    async def test_a_failed_rotation_keeps_a_record_another_rotation_wrote_since(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        store, revoker = _store(_credential("c1", "old"))
        key = f"{_PREFIX}{hash_refresh_token('old')}"
        winner = {"device_id": "c1", "user_id": "user-of-c1", "new_token": "winner"}

        async def another_rotation_writes() -> None:
            await fake_redis.set(key, serialize_any(winner))

        with _failing_commit(another_rotation_writes), pytest.raises(_CommitLost):
            await _rotate(store, "old", revoker)

        assert await get_cache(key) == winner

    async def test_a_rotation_that_committed_keeps_its_record_when_an_after_commit_effect_fails(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        store, revoker = _store(_credential("c1", "old"))
        run_effects = UnitOfWork._run_effects

        async def effects_then_fail(unit: UnitOfWork) -> None:
            await run_effects(unit)
            raise AfterCommitError("side effects failed after commit", [RuntimeError("effect")])

        with (
            patch.object(UnitOfWork, "_run_effects", effects_then_fail),
            pytest.raises(AfterCommitError),
        ):
            await _rotate(store, "old", revoker)

        retried = await _rotate(store, "old", revoker)
        assert store.rows["c1"].refresh_token_hash == hash_refresh_token(retried.refresh_token)
        assert revoker.revoked_ids == []

    async def test_a_failed_rotation_whose_record_redis_cannot_withdraw_still_raises_its_own_error(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        store, revoker = _store(_credential("c1", "old"))

        with (
            _failing_commit(),
            patch.object(fake_redis, "pipeline", side_effect=RedisConnectionError("down")),
            pytest.raises(_CommitLost),
        ):
            await _rotate(store, "old", revoker)
