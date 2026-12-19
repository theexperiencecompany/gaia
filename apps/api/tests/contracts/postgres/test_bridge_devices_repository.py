"""BridgeDevicesRepository on real Postgres: the refresh-credential rotation of paired devices.

rotate is one guarded UPDATE, so a revoked device, an already-rotated hash and the losing side of
two concurrent rotations all match nothing.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.bridge_devices import BridgeDevicesRepository
from app.db.repositories.users import UserRepository
from app.models.device_models import DeviceStatus

USER = "6812f0b3c9a14e2b7d5a91cc"
OTHER = "6812f0b3c9a14e2b7d5a91cd"
CURRENT = "a" * 64
NEXT = "b" * 64
ROTATED_AT = datetime(2026, 12, 19, 9, 30, tzinfo=UTC)

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser) -> BridgeDevicesRepository:
    for user in (USER, OTHER):
        await make_user(user)
    return BridgeDevicesRepository()


async def _seed(
    engine: AsyncEngine,
    device_id: str,
    token_hash: str,
    *,
    user_id: str = USER,
    status: DeviceStatus = DeviceStatus.ACTIVE,
) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO bridge_devices (id, user_id, name, status, refresh_token_hash)"
                " VALUES (:id, :user_id, 'Laptop', :status, :hash)"
            ),
            {"id": device_id, "user_id": user_id, "status": status.value, "hash": token_hash},
        )


class TestRotate:
    async def test_rotate_moves_the_current_hash_to_previous_and_stamps_last_seen(
        self, repo, pg_engine
    ):
        await _seed(pg_engine, "dev1", CURRENT)
        await _seed(pg_engine, "decoy", "c" * 64)

        rotated = await repo.rotate(CURRENT, NEXT, at=ROTATED_AT)

        assert rotated is not None
        assert (rotated.id, rotated.user_id, rotated.status) == ("dev1", USER, DeviceStatus.ACTIVE)
        assert (rotated.refresh_token_hash, rotated.previous_refresh_token_hash) == (NEXT, CURRENT)
        assert rotated.last_seen_at == ROTATED_AT
        assert await repo.get("dev1") == rotated
        decoy = await repo.get("decoy")
        assert decoy is not None
        assert (decoy.refresh_token_hash, decoy.previous_refresh_token_hash) == ("c" * 64, None)

    async def test_rotate_refuses_a_revoked_device_and_leaves_it_untouched(self, repo, pg_engine):
        await _seed(pg_engine, "dev1", CURRENT, status=DeviceStatus.REVOKED)

        assert await repo.rotate(CURRENT, NEXT, at=ROTATED_AT) is None

        held = await repo.get("dev1")
        assert held is not None
        assert (held.refresh_token_hash, held.last_seen_at) == (CURRENT, None)

    async def test_rotate_refuses_a_hash_already_rotated_away(self, repo, pg_engine):
        await _seed(pg_engine, "dev1", CURRENT)
        await repo.rotate(CURRENT, NEXT, at=ROTATED_AT)

        assert await repo.rotate(CURRENT, "d" * 64, at=ROTATED_AT) is None

        held = await repo.get("dev1")
        assert held is not None and held.refresh_token_hash == NEXT

    async def test_of_two_concurrent_rotations_of_one_hash_exactly_one_lands(self, repo, pg_engine):
        await _seed(pg_engine, "dev1", CURRENT)

        outcomes = await asyncio.gather(
            repo.rotate(CURRENT, NEXT, at=ROTATED_AT),
            repo.rotate(CURRENT, "d" * 64, at=ROTATED_AT),
        )

        landed = [outcome for outcome in outcomes if outcome is not None]
        assert len(landed) == 1
        held = await repo.get("dev1")
        assert held is not None
        assert held.refresh_token_hash == landed[0].refresh_token_hash
        assert held.previous_refresh_token_hash == CURRENT


class TestFinders:
    async def test_find_by_refresh_hash_matches_the_current_hash_in_any_status(
        self, repo, pg_engine
    ):
        await _seed(pg_engine, "dev1", CURRENT, status=DeviceStatus.REVOKED)

        found = await repo.find_by_refresh_hash(CURRENT)

        assert found is not None and found.id == "dev1" and not found.is_active
        assert await repo.find_by_refresh_hash(NEXT) is None

    async def test_find_by_previous_hash_matches_only_the_rotated_away_hash(self, repo, pg_engine):
        await _seed(pg_engine, "dev1", CURRENT)
        await repo.rotate(CURRENT, NEXT, at=ROTATED_AT)

        found = await repo.find_by_previous_hash(CURRENT)

        assert found is not None and found.id == "dev1"
        assert await repo.find_by_previous_hash(NEXT) is None


class TestRevoke:
    async def test_revoke_marks_the_users_device_revoked(self, repo, pg_engine):
        await _seed(pg_engine, "dev1", CURRENT)
        await _seed(pg_engine, "dev2", NEXT)

        revoked = await repo.revoke("dev1", user_id=USER)

        assert revoked is not None and revoked.status == DeviceStatus.REVOKED
        other = await repo.get("dev2")
        assert other is not None and other.is_active

    async def test_revoke_of_another_users_device_changes_nothing(self, repo, pg_engine):
        await _seed(pg_engine, "dev1", CURRENT)

        assert await repo.revoke("dev1", user_id=OTHER) is None
        assert await repo.revoke("missing", user_id=USER) is None

        held = await repo.get("dev1")
        assert held is not None and held.is_active

    async def test_revoking_a_revoked_device_again_still_finds_it(self, repo, pg_engine):
        await _seed(pg_engine, "dev1", CURRENT, status=DeviceStatus.REVOKED)

        revoked = await repo.revoke("dev1", user_id=USER)

        assert revoked is not None and revoked.status == DeviceStatus.REVOKED


async def test_deleting_the_user_takes_their_devices(repo, pg_engine):
    await _seed(pg_engine, "dev1", CURRENT)

    await UserRepository().delete(USER)

    assert await repo.get("dev1") is None
