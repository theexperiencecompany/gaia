"""A user's quiet hours: when they end, and the class of a message that broke through them."""

from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.constants.notifications import ProactiveMessageClass
from app.models.quiet_hours_models import QuietHours
from app.models.user_models import UserDocument
from app.services.quiet_hours import message_class, quiet_hours_end


@pytest.fixture
def owner() -> Iterator[AsyncMock]:
    user = UserDocument(
        email="user@example.com",
        id="c6c289e49e9c05b214586038",
        timezone="Asia/Kolkata",
        quiet_hours=QuietHours(enabled=True, start_hour=17, end_hour=19),
    )
    with patch("app.services.quiet_hours.user_repository.get", AsyncMock(return_value=user)) as get:
        yield get


class TestQuietHoursEnd:
    async def test_inside_the_users_own_window_it_is_when_that_window_ends(
        self, owner: AsyncMock
    ) -> None:
        # 12:00 UTC is 17:30 in Kolkata, inside their 17-19 window, which ends 13:30 UTC.
        with time_machine.travel(datetime(2026, 10, 14, 12, 0, tzinfo=UTC), tick=False):
            end = await quiet_hours_end("c6c289e49e9c05b214586038")

        assert end == datetime(2026, 10, 14, 13, 30, tzinfo=UTC)
        owner.assert_awaited_once_with("c6c289e49e9c05b214586038")

    async def test_outside_the_window_there_is_nothing_to_wait_for(self, owner: AsyncMock) -> None:
        with time_machine.travel(datetime(2026, 10, 14, 6, 0, tzinfo=UTC), tick=False):
            end = await quiet_hours_end("c6c289e49e9c05b214586038")

        assert end is None

    @pytest.mark.parametrize(
        "theirs",
        [
            QuietHours(enabled=False, start_hour=17, end_hour=19),
            QuietHours(enabled=True, start_hour=22, end_hour=2),
        ],
    )
    async def test_what_must_wait_for_morning_does_whatever_they_set(
        self, owner: AsyncMock, theirs: QuietHours
    ) -> None:
        owner.return_value = owner.return_value.model_copy(update={"quiet_hours": theirs})
        # 03:00 in Kolkata; the default quiet hours end at 08:00 there.
        with time_machine.travel(datetime(2026, 10, 13, 21, 30, tzinfo=UTC), tick=False):
            assert await quiet_hours_end("c6c289e49e9c05b214586038") is None
            end = await quiet_hours_end("c6c289e49e9c05b214586038", or_default=True)

        assert end == datetime(2026, 10, 14, 2, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    ("broke_through", "expected"),
    [(True, ProactiveMessageClass.URGENT), (False, ProactiveMessageClass.ROUTINE)],
)
def test_only_a_message_that_broke_through_quiet_hours_is_urgent(
    broke_through: bool, expected: ProactiveMessageClass
) -> None:
    assert message_class(broke_through) is expected
