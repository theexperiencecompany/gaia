"""MobileDevicesRepository on real Postgres: one row and one live token per linked phone."""

from datetime import UTC, datetime, timedelta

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


def _link(token_hash: str, **fields: object) -> MobileDeviceLink:
    return MobileDeviceLink.model_validate(
        {
            "user_id": USER,
            "device_id": "install-1",
            "name": "Test iPhone",
            "platform": PlatformType.IOS,
            "token_hash": token_hash,
            **fields,
        }
    )


def _is_now(moment: datetime | None) -> bool:
    return moment is not None and abs(datetime.now(UTC) - moment) < timedelta(minutes=1)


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


async def test_a_new_link_stores_the_phone_as_it_described_itself(
    repo: MobileDevicesRepository,
) -> None:
    device, is_new = await repo.record_link(
        _link("hash", name="Work", model="Pixel 9", platform="android", os_version="17")
    )

    assert is_new is True
    assert (device.name, device.model, device.platform, device.os_version) == (
        "Work",
        "Pixel 9",
        PlatformType.ANDROID,
        "17",
    )
    assert _is_now(device.last_seen_at)
    assert _is_now(device.created_at)


async def test_linking_again_refreshes_the_phone_in_place(repo: MobileDevicesRepository) -> None:
    first, _ = await repo.record_link(_link("old", model="iPhone 17", os_version="27.2"))

    again, is_new = await repo.record_link(_link("new", model="iPhone 18", os_version="27.3"))

    assert is_new is False
    assert again.id == first.id
    assert (again.model, again.os_version) == ("iPhone 18", "27.3")
    assert again.last_seen_at is not None
    assert first.last_seen_at is not None
    assert again.last_seen_at > first.last_seen_at


async def test_a_phone_is_one_link_per_account_and_install(repo: MobileDevicesRepository) -> None:
    """The same install on another account, or another install on this one, never replaces a link."""
    mine, _ = await repo.record_link(_link("mine"))
    theirs, theirs_is_new = await repo.record_link(_link("theirs", user_id=OTHER))
    second, second_is_new = await repo.record_link(_link("second", device_id="install-2"))

    assert (theirs_is_new, second_is_new) == (True, True)
    assert [device.id for device in await repo.list_devices(USER)] == [second.id, mine.id]
    assert [device.id for device in await repo.list_devices(OTHER)] == [theirs.id]


async def test_a_phone_linked_again_is_listed_first(repo: MobileDevicesRepository) -> None:
    older, _ = await repo.record_link(_link("a", device_id="install-1"))
    newer, _ = await repo.record_link(_link("b", device_id="install-2"))
    await repo.record_link(_link("c", device_id="install-1"))

    assert [device.id for device in await repo.list_devices(USER)] == [older.id, newer.id]
