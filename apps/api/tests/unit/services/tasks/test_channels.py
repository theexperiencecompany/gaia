"""Where a task's own messages go once the user named an app for them."""

import pytest

from app.constants.notifications import NotificationChannel
from app.services.tasks.engine.channels import named_channels

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("named", "told"),
    [
        (None, []),
        (NotificationChannel.TELEGRAM, ["inapp", "telegram"]),
        (NotificationChannel.INAPP, ["inapp"]),
    ],
    ids=["none named: found where they are", "an app, and the inbox beside it", "the inbox once"],
)
def test_a_tasks_messages_go_to_the_app_they_named(
    named: NotificationChannel | None, told: list[str]
) -> None:
    assert [str(channel.channel_type) for channel in named_channels(named)] == told
