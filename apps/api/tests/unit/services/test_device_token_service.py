"""Turning notifications on and off for one phone: the limit, and one event per change."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from app.constants.notifications import MAX_DEVICES_PER_USER
from app.models.device_token_models import PlatformType, PushTokenRequest
from app.services import device_token_service
from app.utils.errors import AppError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.notifications import (
    NotificationPushDisabled,
    NotificationPushEnabled,
)

pytestmark = pytest.mark.unit

USER_ID = "507f1f77bcf86cd799439011"
PHONE = PushTokenRequest(
    token="ExponentPushToken[abc]", platform=PlatformType.ANDROID, device_id="pixel-9"
)


@pytest.fixture
def repo() -> Iterator[MagicMock]:
    phones = MagicMock(
        count_other_phones=AsyncMock(return_value=0),
        register=AsyncMock(return_value=True),
        delete_for_device=AsyncMock(return_value=True),
    )
    with patch.object(device_token_service, "device_token_repository", phones):
        yield phones


@pytest.fixture
def captured() -> Iterator[MagicMock]:
    with patch.object(device_token_service, "capture") as capture:
        yield capture


async def test_a_phone_is_counted_once_however_often_the_app_renews_it(
    repo: MagicMock, captured: MagicMock
) -> None:
    repo.register.side_effect = [True, False]

    await device_token_service.turn_on(USER_ID, PHONE)
    await device_token_service.turn_on(USER_ID, PHONE)

    assert (
        repo.register.await_args_list
        == [
            call(
                user_id=USER_ID,
                token="ExponentPushToken[abc]",
                platform=PlatformType.ANDROID,
                device_id="pixel-9",
            )
        ]
        * 2
    )
    captured.assert_called_once_with(UserId(USER_ID), NotificationPushEnabled(platform="android"))


async def test_the_last_phone_the_limit_allows_is_turned_on(
    repo: MagicMock, captured: MagicMock
) -> None:
    repo.count_other_phones.return_value = MAX_DEVICES_PER_USER - 1

    await device_token_service.turn_on(USER_ID, PHONE)

    repo.count_other_phones.assert_awaited_once_with(USER_ID, "pixel-9")
    repo.register.assert_awaited_once()


async def test_one_more_than_the_limit_is_refused(repo: MagicMock, captured: MagicMock) -> None:
    repo.count_other_phones.return_value = MAX_DEVICES_PER_USER

    with pytest.raises(AppError) as refused:
        await device_token_service.turn_on(USER_ID, PHONE)

    assert (refused.value.status_code, refused.value.code) == (409, "too_many_phones")
    assert refused.value.message == "Notifications are already on for 10 phones"
    assert refused.value.fix == (
        "Turn them off on a phone you no longer use, or unlink it on the web."
    )
    repo.register.assert_not_awaited()
    captured.assert_not_called()


async def test_turning_off_a_phone_that_was_on_is_counted(
    repo: MagicMock, captured: MagicMock
) -> None:
    repo.delete_for_device.side_effect = [True, False]

    await device_token_service.turn_off(USER_ID, "pixel-9")
    await device_token_service.turn_off(USER_ID, "pixel-9")

    assert repo.delete_for_device.await_args_list == [call(USER_ID, "pixel-9")] * 2
    captured.assert_called_once_with(UserId(USER_ID), NotificationPushDisabled())
