"""Reading and writing the user's chat-channel priority."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.notifications import DEFAULT_CHAT_CHANNEL_PRIORITY
from app.models.user_models import UserDocument
from app.services.delivery.chat_channel import (
    read_channel_order,
    set_chat_channel_priority,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.settings import SettingsChatChannelPriorityUpdated

USER_ID = "507f1f77bcf86cd799439011"


def _user(priority: list[str] | None) -> UserDocument:
    return UserDocument.model_validate(
        {"id": USER_ID, "email": "a@b.c", "chat_channel_priority": priority}
    )


@pytest.fixture(autouse=True)
def phone() -> Iterator[AsyncMock]:
    """No phone of the user's has notifications on, unless a test says so."""
    with patch(
        "app.services.delivery.chat_channel.is_phone_reachable", AsyncMock(return_value=False)
    ) as reachable:
        yield reachable


@pytest.mark.unit
class TestReadChannelOrder:
    async def test_returns_the_stored_order_with_the_phone_first_when_it_does_not_place_it(self):
        with patch(
            "app.services.delivery.chat_channel.user_repository.get",
            new_callable=AsyncMock,
            return_value=_user(["slack", "telegram"]),
        ) as read:
            assert (await read_channel_order(USER_ID)).priority == ["mobile", "slack", "telegram"]
        read.assert_awaited_once_with(USER_ID)

    async def test_falls_back_to_the_default_when_unset(self):
        with patch(
            "app.services.delivery.chat_channel.user_repository.get",
            new_callable=AsyncMock,
            return_value=_user(None),
        ):
            assert (await read_channel_order(USER_ID)).priority == list(
                DEFAULT_CHAT_CHANNEL_PRIORITY
            )

    async def test_falls_back_to_the_default_for_an_unknown_user(self):
        with patch(
            "app.services.delivery.chat_channel.user_repository.get",
            new_callable=AsyncMock,
            return_value=None,
        ):
            assert (await read_channel_order(USER_ID)).priority == list(
                DEFAULT_CHAT_CHANNEL_PRIORITY
            )

    async def test_says_which_app_a_phone_would_take_over_from(self, phone: AsyncMock):
        user = _user(["slack", "telegram"]).model_copy(
            update={
                "platform_links": {"telegram": {"id": "tg-1"}, "slack": {"id": "sl-1"}},
                "notification_channel_prefs": {"slack": False},
            }
        )
        user = UserDocument.model_validate(user.model_dump())
        with patch(
            "app.services.delivery.chat_channel.user_repository.get",
            AsyncMock(return_value=user),
        ):
            before = await read_channel_order(USER_ID)
            phone.return_value = True
            after = await read_channel_order(USER_ID)

        assert (before.phone_reachable, before.phone_replaces) == (False, "telegram")
        assert (after.phone_reachable, after.phone_replaces) == (True, None)
        phone.assert_awaited_with(USER_ID)


@pytest.mark.unit
class TestSetChatChannelPriority:
    async def test_persists_and_reports_the_change(self):
        with (
            patch(
                "app.services.delivery.chat_channel.user_repository.set_chat_channel_priority",
                new_callable=AsyncMock,
            ) as save,
            patch("app.services.delivery.chat_channel.capture") as capture,
        ):
            await set_chat_channel_priority(USER_ID, ["discord", "slack"])

        save.assert_awaited_once_with(USER_ID, ["discord", "slack"])
        capture.assert_called_once_with(
            UserId(USER_ID), SettingsChatChannelPriorityUpdated(first="discord", count=2)
        )
