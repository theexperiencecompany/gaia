"""The worker job that starts a chat user's connector sign-in off the run that asked for it."""

from unittest.mock import AsyncMock, patch

from app.workers.tasks.connector_tasks import connector_chat_connect


async def test_the_job_starts_the_sign_in_in_its_conversation_and_names_the_connector() -> None:
    with patch("app.workers.tasks.connector_tasks.tell_cli_login", AsyncMock()) as tell:
        result = await connector_chat_connect({}, "user-1", "conv-1", "flyctl")

    tell.assert_awaited_once_with("user-1", "conv-1", "flyctl")
    assert result == "connector_chat_connect flyctl"
