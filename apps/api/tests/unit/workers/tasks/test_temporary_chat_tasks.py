"""The cron that deletes temporary chats reports how many went, in the job result and the wide event."""

from datetime import UTC
from unittest.mock import AsyncMock, patch

from app.workers.tasks.temporary_chat_tasks import delete_temporary_chats
from tests.helpers import captured_wide_event, last_await


async def test_the_job_result_and_wide_event_carry_how_many_went() -> None:
    delete = AsyncMock(return_value=3)
    with patch("app.workers.tasks.temporary_chat_tasks.delete_over_temporary_chats", delete):
        async with captured_wide_event() as event:
            result = await delete_temporary_chats({})

    assert last_await(delete).args[0].tzinfo is UTC
    assert result == "deleted=3"
    assert event["temporary_chats"] == {"deleted": 3}
