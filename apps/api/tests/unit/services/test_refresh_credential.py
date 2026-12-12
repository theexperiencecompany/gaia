"""The rotating refresh credential shared by devices and connected-app grants."""

from collections.abc import AsyncIterator, Iterator
import contextlib
from enum import Enum
import hashlib
from typing import ClassVar
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import String, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import StaticPool

from app.constants.refresh_credential import REFRESH_TOKEN_BYTES, REFRESH_TOKEN_RETRY_GRACE_SECONDS
from app.models.refresh_credential import RefreshCredentialMixin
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
from tests.refresh_credential_fakes import NOON_UTC, ClockAtUtcPlusThree, RotationRetryCache

pytestmark = pytest.mark.unit


class _Base(DeclarativeBase):
    pass


class _Status(str, Enum):
    ACTIVE = "active"
    REVOKED = "revoked"


_RETRY_PREFIX = "test:refreshretry:"


class _Credential(RefreshCredentialMixin, _Base):
    __tablename__ = "test_refresh_credentials"
    refresh_retry_prefix: ClassVar[str] = _RETRY_PREFIX

    status: Mapped[_Status] = mapped_column(String, default=_Status.ACTIVE, nullable=False)

    @property
    def is_active(self) -> bool:
        return self.status == _Status.ACTIVE


class _Revoker:
    """Stands in for a host's on-replay teardown; records what it was asked to revoke."""

    def __init__(self) -> None:
        self.revoked_ids: list[str] = []

    async def __call__(self, session: AsyncSession, credential: _Credential) -> None:
        self.revoked_ids.append(credential.id)
        credential.status = _Status.REVOKED
        await session.commit()


@pytest.fixture
async def sessions() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(_Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    @contextlib.asynccontextmanager
    async def _session() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session

    with patch.object(refresh_credential, "get_db_session", _session):
        yield maker
    await engine.dispose()


@pytest.fixture
def cache() -> Iterator[RotationRetryCache]:
    fake = RotationRetryCache()
    with patch.object(refresh_credential, "redis_cache", fake):
        yield fake


async def _seed(
    sessions: async_sessionmaker[AsyncSession],
    credential_id: str,
    token: str,
    status: _Status = _Status.ACTIVE,
) -> None:
    async with sessions() as s:
        s.add(
            _Credential(
                id=credential_id,
                user_id=f"user-of-{credential_id}",
                refresh_token_hash=hash_refresh_token(token),
                status=status,
            )
        )
        await s.commit()


async def _row(sessions: async_sessionmaker[AsyncSession], credential_id: str) -> _Credential:
    async with sessions() as s:
        return (
            await s.execute(select(_Credential).where(_Credential.id == credential_id))
        ).scalar_one()


class TestHostContract:
    def test_a_host_without_its_own_retry_prefix_fails_at_definition_and_is_never_mapped(
        self,
    ) -> None:
        class _IsolatedBase(DeclarativeBase):
            pass

        with pytest.raises(TypeError, match="must set refresh_retry_prefix"):

            class _Forgetful(RefreshCredentialMixin, _IsolatedBase):
                __tablename__ = "test_forgetful_credentials"

                @property
                def is_active(self) -> bool:
                    return True

        assert "test_forgetful_credentials" not in _IsolatedBase.metadata.tables

    def test_a_host_that_sets_its_retry_prefix_is_mapped(self) -> None:
        class _IsolatedBase(DeclarativeBase):
            pass

        class _Complete(RefreshCredentialMixin, _IsolatedBase):
            __tablename__ = "test_complete_credentials"
            refresh_retry_prefix: ClassVar[str] = _RETRY_PREFIX

            @property
            def is_active(self) -> bool:
                return True

        assert _Complete.refresh_retry_prefix == _RETRY_PREFIX
        assert "test_complete_credentials" in _IsolatedBase.metadata.tables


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
    async def test_a_rotation_swaps_the_hashes_and_stamps_last_seen(
        self, sessions: async_sessionmaker[AsyncSession], cache: RotationRetryCache
    ) -> None:
        await _seed(sessions, "c1", "old")
        await _seed(sessions, "decoy", "decoy-token")

        rotated = await rotate_refresh_credential(_Credential, "old", _Revoker())

        assert (rotated.credential_id, rotated.user_id) == ("c1", "user-of-c1")
        row = await _row(sessions, "c1")
        assert row.refresh_token_hash == hash_refresh_token(rotated.refresh_token)
        assert row.previous_refresh_token_hash == hash_refresh_token("old")
        assert row.last_seen_at is not None
        decoy = await _row(sessions, "decoy")
        assert decoy.refresh_token_hash == hash_refresh_token("decoy-token")
        assert decoy.previous_refresh_token_hash is None

    async def test_a_rotation_stamps_last_seen_in_utc(
        self, sessions: async_sessionmaker[AsyncSession], cache: RotationRetryCache
    ) -> None:
        await _seed(sessions, "c1", "old")

        with patch.object(refresh_credential, "datetime", ClockAtUtcPlusThree):
            await rotate_refresh_credential(_Credential, "old", _Revoker())

        assert (await _row(sessions, "c1")).last_seen_at == NOON_UTC.replace(tzinfo=None)

    async def test_a_rotation_records_its_replacement_for_the_grace_window(
        self, sessions: async_sessionmaker[AsyncSession], cache: RotationRetryCache
    ) -> None:
        await _seed(sessions, "c1", "old")

        rotated = await rotate_refresh_credential(_Credential, "old", _Revoker())

        key = f"{_RETRY_PREFIX}{hash_refresh_token('old')}"
        assert cache.store == {
            key: RotatedCredential(
                credential_id="c1", user_id="user-of-c1", refresh_token=rotated.refresh_token
            )
        }
        assert cache.ttls[key] == REFRESH_TOKEN_RETRY_GRACE_SECONDS

    async def test_a_retry_inside_the_grace_window_gets_the_same_replacement(
        self, sessions: async_sessionmaker[AsyncSession], cache: RotationRetryCache
    ) -> None:
        await _seed(sessions, "c1", "old")
        revoker = _Revoker()

        first = await rotate_refresh_credential(_Credential, "old", revoker)
        retried = await rotate_refresh_credential(_Credential, "old", revoker)

        assert retried == first
        assert isinstance(retried, RotatedCredential)
        assert revoker.revoked_ids == []

    async def test_a_retry_for_a_credential_revoked_inside_the_window_is_rejected(
        self, sessions: async_sessionmaker[AsyncSession], cache: RotationRetryCache
    ) -> None:
        await _seed(sessions, "c1", "old")
        await rotate_refresh_credential(_Credential, "old", _Revoker())
        async with sessions() as s:
            row = (await s.execute(select(_Credential))).scalar_one()
            row.status = _Status.REVOKED
            await s.commit()

        with pytest.raises(CredentialRevoked):
            await rotate_refresh_credential(_Credential, "old", _Revoker())

    async def test_an_unknown_token_is_rejected_without_revoking_anything(
        self, sessions: async_sessionmaker[AsyncSession], cache: RotationRetryCache
    ) -> None:
        await _seed(sessions, "c1", "old")
        revoker = _Revoker()

        with pytest.raises(InvalidRefreshToken):
            await rotate_refresh_credential(_Credential, "never-issued", revoker)

        assert revoker.revoked_ids == []
        assert cache.store == {}
        assert (await _row(sessions, "c1")).refresh_token_hash == hash_refresh_token("old")

    async def test_replaying_a_rotated_token_after_the_window_revokes_the_credential(
        self, sessions: async_sessionmaker[AsyncSession], cache: RotationRetryCache
    ) -> None:
        await _seed(sessions, "c1", "old")
        await _seed(sessions, "decoy", "decoy-token")
        revoker = _Revoker()
        rotated = await rotate_refresh_credential(_Credential, "old", revoker)
        cache.store.clear()

        with pytest.raises(InvalidRefreshToken):
            await rotate_refresh_credential(_Credential, "old", revoker)

        assert revoker.revoked_ids == ["c1"]
        assert (await _row(sessions, "decoy")).status == _Status.ACTIVE
        with pytest.raises(CredentialRevoked):
            await rotate_refresh_credential(_Credential, rotated.refresh_token, revoker)

    async def test_replaying_a_token_of_an_already_revoked_credential_does_not_revoke_again(
        self, sessions: async_sessionmaker[AsyncSession], cache: RotationRetryCache
    ) -> None:
        await _seed(sessions, "c1", "old")
        revoker = _Revoker()
        await rotate_refresh_credential(_Credential, "old", revoker)
        async with sessions() as s:
            row = (await s.execute(select(_Credential))).scalar_one()
            row.status = _Status.REVOKED
            await s.commit()
        cache.store.clear()

        with pytest.raises(InvalidRefreshToken):
            await rotate_refresh_credential(_Credential, "old", revoker)

        assert revoker.revoked_ids == []

    async def test_a_revoked_credential_cannot_rotate(
        self, sessions: async_sessionmaker[AsyncSession], cache: RotationRetryCache
    ) -> None:
        await _seed(sessions, "c1", "old", status=_Status.REVOKED)

        with pytest.raises(CredentialRevoked):
            await rotate_refresh_credential(_Credential, "old", _Revoker())

        row = await _row(sessions, "c1")
        assert row.refresh_token_hash == hash_refresh_token("old")
        assert cache.store == {}

    async def test_a_rotation_whose_retry_record_was_not_stored_leaves_the_token_working(
        self, sessions: async_sessionmaker[AsyncSession], cache: RotationRetryCache
    ) -> None:
        await _seed(sessions, "c1", "old")

        with (
            patch.object(cache, "set", AsyncMock(return_value=False)),
            pytest.raises(RetryRecordNotStored),
        ):
            await rotate_refresh_credential(_Credential, "old", _Revoker())

        assert (await _row(sessions, "c1")).refresh_token_hash == hash_refresh_token("old")
        rotated = await rotate_refresh_credential(_Credential, "old", _Revoker())
        assert (await _row(sessions, "c1")).refresh_token_hash == hash_refresh_token(
            rotated.refresh_token
        )

    async def test_a_retry_record_left_by_a_rotation_whose_commit_failed_hands_out_no_unstored_token(
        self, sessions: async_sessionmaker[AsyncSession], cache: RotationRetryCache
    ) -> None:
        await _seed(sessions, "c1", "old")
        revoker = _Revoker()
        with (
            patch.object(
                AsyncSession, "commit", AsyncMock(side_effect=RuntimeError("commit failed"))
            ),
            pytest.raises(RuntimeError),
        ):
            await rotate_refresh_credential(_Credential, "old", revoker)
        (unstored,) = cache.store.values()
        assert (await _row(sessions, "c1")).refresh_token_hash == hash_refresh_token("old")

        retried = await rotate_refresh_credential(_Credential, "old", revoker)

        assert retried.refresh_token != unstored.refresh_token
        assert (await _row(sessions, "c1")).refresh_token_hash == hash_refresh_token(
            retried.refresh_token
        )
        with pytest.raises(InvalidRefreshToken):
            await rotate_refresh_credential(_Credential, unstored.refresh_token, revoker)
        assert revoker.revoked_ids == []

    async def test_a_retry_record_of_a_rotation_that_never_committed_does_not_shadow_the_token(
        self, sessions: async_sessionmaker[AsyncSession], cache: RotationRetryCache
    ) -> None:
        await _seed(sessions, "c1", "old")
        ghost = RotatedCredential(credential_id="c1", user_id="user-of-c1", refresh_token="ghost")
        await cache.set(f"{_RETRY_PREFIX}{hash_refresh_token('old')}", ghost, ttl=60)

        rotated = await rotate_refresh_credential(_Credential, "old", _Revoker())

        assert rotated.refresh_token != "ghost"
        assert (await _row(sessions, "c1")).refresh_token_hash == hash_refresh_token(
            rotated.refresh_token
        )
