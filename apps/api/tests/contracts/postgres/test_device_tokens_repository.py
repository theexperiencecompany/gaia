"""DeviceTokensRepository on real Postgres: one row per Expo push token.

The UNIQUE token column is what decides who holds a token.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.device_tokens import DeviceTokensRepository
from app.db.repositories.mobile_devices import mobile_devices_repository
from app.db.repositories.users import UserRepository
from app.models.device_token_models import DeviceTokenUpdate, PlatformType
from app.models.mobile_device_models import MobileDeviceLink
from app.utils.errors import EmptyUpdateError

USER = "6812f0b3c9a14e2b7d5a91cc"
OTHER = "6812f0b3c9a14e2b7d5a91cd"
TOKEN = "ExponentPushToken[aaaaaaaaaaaaaaaaaaaaaa]"
SECOND_TOKEN = "ExponentPushToken[bbbbbbbbbbbbbbbbbbbbbb]"
LONG_AGO = datetime(2026, 1, 11, 10, 0, tzinfo=UTC)
NOBODY = "6812f0b3c9a14e2b7d5a91ce"


@pytest.fixture
async def repo(make_user: MakeUser) -> DeviceTokensRepository:
    for user in (USER, OTHER, NOBODY):
        await make_user(user)
    return DeviceTokensRepository()


async def _rows(engine: AsyncEngine, sql: str, **params: object) -> list[tuple[object, ...]]:
    async with engine.begin() as connection:
        await connection.execute(text("SET LOCAL session_replication_role = replica"))
        result = await connection.execute(text(sql), params)
        return [tuple(row) for row in result.fetchall()] if result.returns_rows else []


async def _register(
    repo: DeviceTokensRepository,
    token: str = TOKEN,
    user_id: str = USER,
    platform: PlatformType = PlatformType.IOS,
    device_id: str | None = None,
) -> bool:
    phone = device_id or ("iphone-15" if token == TOKEN else f"phone-of-{token}")
    return await repo.register(user_id=user_id, token=token, platform=platform, device_id=phone)


pytestmark = pytest.mark.usefixtures("pg_engine")


async def _active(repo: DeviceTokensRepository, user_id: str) -> list[str]:
    held = [
        await repo.get(token, user_id=user_id)
        for token in (
            TOKEN,
            SECOND_TOKEN,
            "ExponentPushToken[another-phone]",
            "ExponentPushToken[cccccccccccccccccccccc]",
        )
    ]
    return [device.token for device in held if device is not None and device.is_active]


class TestDeviceTokensRepository:
    async def test_a_new_token_is_stored_with_exactly_the_documented_fields(self, repo, pg_engine):
        before = datetime.now(UTC)

        is_new = await _register(repo)

        assert is_new is True
        [(user_id, platform, device_id, is_active, created_at, updated_at)] = await _rows(
            pg_engine,
            "SELECT user_id, platform, device_id, is_active, created_at, updated_at"
            " FROM device_tokens WHERE token = :token",
            token=TOKEN,
        )
        assert (user_id, platform, device_id, is_active) == (USER, "ios", "iphone-15", True)
        assert isinstance(created_at, datetime)
        assert isinstance(updated_at, datetime)
        assert before <= created_at == updated_at <= datetime.now(UTC)

    async def test_registering_a_known_token_updates_it_in_place_and_keeps_created_at(
        self, repo, pg_engine
    ):
        await _register(repo)
        await _rows(
            pg_engine,
            "UPDATE device_tokens SET created_at = :at, updated_at = :at",
            at=LONG_AGO,
        )

        assert await _register(repo) is False
        is_new = await _register(repo, platform=PlatformType.ANDROID, device_id="pixel-9")

        assert is_new is True
        assert await _rows(pg_engine, "SELECT count(*) FROM device_tokens") == [(1,)]
        device = await repo.get(TOKEN, user_id=USER)
        assert device is not None
        assert (device.platform, device.device_id) == (PlatformType.ANDROID, "pixel-9")
        assert device.created_at == LONG_AGO
        assert device.updated_at > LONG_AGO

    async def test_a_phones_new_token_replaces_its_old_one(self, repo):
        """Apple turns a phone's token over; the old one would ring it a second time."""
        assert await _register(repo, TOKEN, device_id="iphone-15") is True
        await _register(repo, "ExponentPushToken[another-phone]", device_id="ipad")

        assert await _register(repo, SECOND_TOKEN, device_id="iphone-15") is False

        assert sorted(await _active(repo, USER)) == sorted(
            [SECOND_TOKEN, "ExponentPushToken[another-phone]"]
        )

    async def test_the_next_person_on_a_phone_takes_it_from_the_last(self, repo):
        await _register(repo, TOKEN, user_id=OTHER, device_id="iphone-15")

        assert await _register(repo, SECOND_TOKEN, device_id="iphone-15") is True

        assert await _active(repo, OTHER) == []

    async def test_signing_out_deletes_this_phones_token_alone(self, repo):
        await _register(repo, TOKEN, device_id="iphone-15")
        await _register(repo, SECOND_TOKEN, device_id="ipad")

        assert await repo.delete_for_device(USER, "iphone-15") is True

        assert await _active(repo, USER) == [SECOND_TOKEN]

    async def test_leaving_deletes_every_phone_of_that_person_alone(self, repo):
        await _register(repo, TOKEN, device_id="iphone-15")
        await _register(repo, SECOND_TOKEN, device_id="ipad")
        await _register(repo, "ExponentPushToken[another-phone]", user_id=OTHER)

        assert await repo.delete_for_user(USER) == 2

        assert await repo.count_for_user(USER) == 0
        assert await _active(repo, OTHER) == ["ExponentPushToken[another-phone]"]

    async def test_a_late_sign_out_leaves_the_next_person_on_the_phone(self, repo):
        await _register(repo, TOKEN, user_id=OTHER, device_id="iphone-15")

        assert await repo.delete_for_device(USER, "iphone-15") is False

        assert await _active(repo, OTHER) == [TOKEN]

    async def test_other_phones_are_counted_without_this_one(self, repo):
        await _register(repo, TOKEN, device_id="iphone-15")
        await _register(repo, SECOND_TOKEN, device_id="ipad")
        await _register(repo, "ExponentPushToken[theirs]", user_id=OTHER, device_id="theirs")

        assert await repo.count_other_phones(USER, "iphone-15") == 1
        assert await repo.count_other_phones(USER, "a-new-phone") == 2

    async def test_a_token_registered_by_another_user_moves_to_them(self, repo, pg_engine):
        await _register(repo, user_id=USER)

        is_new = await _register(repo, user_id=OTHER)

        assert is_new is True
        assert await _rows(pg_engine, "SELECT count(*) FROM device_tokens") == [(1,)]
        assert await repo.get(TOKEN, user_id=USER) is None
        moved = await repo.get(TOKEN, user_id=OTHER)
        assert moved is not None and moved.user_id == OTHER

    async def test_get_reads_a_token_only_for_the_user_holding_it(self, repo):
        await _register(repo, device_id="iphone-15")

        held = await repo.get(TOKEN, user_id=USER)

        assert held is not None
        assert (held.token, held.user_id, held.platform) == (TOKEN, USER, PlatformType.IOS)
        assert (held.device_id, held.is_active) == ("iphone-15", True)
        assert await repo.get(TOKEN, user_id=OTHER) is None
        assert await repo.get(SECOND_TOKEN, user_id=USER) is None

    async def test_update_changes_only_the_named_fields_and_returns_the_after_state(self, repo):
        await _register(repo, device_id="iphone-15")

        updated = await repo.update(
            TOKEN, user_id=USER, update=DeviceTokenUpdate(platform=PlatformType.ANDROID)
        )

        assert updated is not None
        assert (updated.platform, updated.device_id, updated.is_active) == (
            PlatformType.ANDROID,
            "iphone-15",
            True,
        )
        assert await repo.get(TOKEN, user_id=USER) == updated

    async def test_update_clears_the_device_id_when_it_is_set_to_none(self, repo):
        await _register(repo, device_id="iphone-15")

        updated = await repo.update(TOKEN, user_id=USER, update=DeviceTokenUpdate(device_id=None))

        assert updated is not None and updated.device_id is None

    async def test_update_of_a_token_another_user_holds_changes_nothing(self, repo):
        await _register(repo)

        refused = await repo.update(TOKEN, user_id=OTHER, update=DeviceTokenUpdate(is_active=False))

        assert refused is None
        held = await repo.get(TOKEN, user_id=USER)
        assert held is not None and held.is_active is True

    async def test_an_empty_update_is_refused(self, repo):
        await _register(repo)

        with pytest.raises(EmptyUpdateError):
            await repo.update(TOKEN, user_id=USER, update=DeviceTokenUpdate())

    async def test_delete_removes_a_token_only_for_the_user_holding_it(self, repo):
        await _register(repo)

        assert await repo.delete(TOKEN, user_id=OTHER) is False
        assert await repo.get(TOKEN, user_id=USER) is not None
        assert await repo.delete(TOKEN, user_id=USER) is True
        assert await repo.get(TOKEN, user_id=USER) is None
        assert await repo.delete(TOKEN, user_id=USER) is False

    async def test_count_for_user_counts_inactive_tokens_and_no_one_elses(self, repo):
        await _register(repo, TOKEN)
        await _register(repo, SECOND_TOKEN)
        await _register(repo, "ExponentPushToken[cccccccccccccccccccccc]", user_id=OTHER)
        await repo.deactivate([SECOND_TOKEN])

        assert await repo.count_for_user(USER) == 2
        assert await repo.count_for_user(OTHER) == 1
        assert await repo.count_for_user(NOBODY) == 0

    async def test_deactivate_marks_the_named_tokens_inactive_across_users(self, repo):
        third = "ExponentPushToken[cccccccccccccccccccccc]"
        await _register(repo, TOKEN)
        await _register(repo, SECOND_TOKEN)
        await _register(repo, third, user_id=OTHER)

        await repo.deactivate([SECOND_TOKEN, third, "ExponentPushToken[never-registered]"])

        assert await _active(repo, USER) == [TOKEN]
        assert await _active(repo, OTHER) == []
        kept = await repo.get(third, user_id=OTHER)
        assert kept is not None and kept.is_active is False

    async def test_registering_a_deactivated_token_again_reactivates_it(self, repo):
        await _register(repo)
        await repo.deactivate([TOKEN])
        assert await _active(repo, USER) == []

        await _register(repo)

        assert await _active(repo, USER) == [TOKEN]

    async def test_deleting_the_user_takes_their_tokens(self, repo):
        await _register(repo)

        await UserRepository().delete(USER)

        assert await repo.count_for_user(USER) == 0

    @pytest.mark.parametrize(
        ("linked_to", "linked_as", "on", "in_reach"),
        [
            pytest.param(USER, "iphone-15", True, True, id="their-linked-phone"),
            pytest.param(USER, "another-install", True, False, id="registered-and-never-linked"),
            pytest.param(OTHER, "iphone-15", True, False, id="linked-to-someone-else"),
            pytest.param(USER, "iphone-15", False, False, id="turned-off"),
        ],
    )
    async def test_only_a_linked_phone_with_notifications_on_is_in_reach(
        self, repo, linked_to, linked_as, on, in_reach
    ):
        await mobile_devices_repository.record_link(
            MobileDeviceLink(
                user_id=linked_to, device_id=linked_as, name="Test iPhone", token_hash="hash"
            )
        )
        await _register(repo, device_id="iphone-15")
        if not on:
            await repo.deactivate([TOKEN])
        now = datetime.now(UTC)

        reached = await repo.list_active_since(USER, now - timedelta(minutes=1))
        assert reached == ([TOKEN] if in_reach else [])
        held = await repo.get(TOKEN, user_id=USER)
        assert held is not None
        for platform, tokens in ((PlatformType.IOS, reached), (PlatformType.ANDROID, [])):
            asked = await repo.list_active_since(
                USER, now - timedelta(minutes=1), platform=platform
            )
            assert asked == tokens
        assert await repo.list_active_since(USER, held.updated_at) == []
        assert await repo.list_active_since(OTHER, now - timedelta(minutes=1)) == []
