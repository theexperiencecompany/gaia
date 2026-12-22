"""MobileDevicesRepository on real Postgres: one row and one live token per linked phone."""

import pytest
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.mobile_devices import MobileDevicesRepository
from app.models.device_token_models import PlatformType
from app.models.mobile_device_models import MobileDeviceLink

USER = "6812f0b3c9a14e2b7d5a91cc"
OTHER = "6812f0b3c9a14e2b7d5a91cd"

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser) -> MobileDevicesRepository:
    for user in (USER, OTHER):
        await make_user(user)
    return MobileDevicesRepository()


def _link(token_hash: str, *, name: str = "Test iPhone") -> MobileDeviceLink:
    return MobileDeviceLink(
        user_id=USER,
        device_id="install-1",
        name=name,
        platform=PlatformType.IOS,
        token_hash=token_hash,
    )


async def test_linking_the_same_phone_again_replaces_its_token(
    repo: MobileDevicesRepository,
) -> None:
    await repo.record_link(_link("old"))
    await repo.record_link(_link("new", name="Renamed"))

    assert [device.name for device in await repo.list_devices(USER)] == ["Renamed"]
    assert await repo.get_by_token_hash("old") is None
    linked = await repo.get_by_token_hash("new")
    assert linked is not None
    assert linked.user_id == USER


async def test_only_the_owner_can_unlink_and_unlinking_revokes_the_token(
    repo: MobileDevicesRepository,
) -> None:
    device, _ = await repo.record_link(_link("hash"))

    assert not await repo.delete(device.id, user_id=OTHER)
    assert await repo.get_by_token_hash("hash") is not None
    assert await repo.delete(device.id, user_id=USER)
    assert await repo.get_by_token_hash("hash") is None
