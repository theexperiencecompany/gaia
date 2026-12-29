"""The bot route that streams a platform's bot the conversations it has to follow."""

import asyncio
from collections.abc import AsyncGenerator
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
import pytest

from app.api.v1.endpoints.bot_conversations import stream_conversations_to_follow
from app.constants.chat import ConversationSource
from app.models.conversation_send_models import ActiveBotConversation, BotToFollow

MODULE = "app.api.v1.endpoints.bot_conversations"
OWED = BotToFollow(
    conversations=[
        ActiveBotConversation(
            conversation_id="c1", platform_user_id="pu1", channel_id=None, is_dm=True, after_seq=7
        )
    ]
)


def _request(*, key_valid: bool, disconnected: list[bool] | None = None) -> MagicMock:
    return MagicMock(
        state=SimpleNamespace(bot_api_key_valid=key_valid),
        is_disconnected=AsyncMock(side_effect=disconnected or [False] * 5),
    )


async def _owed_then_silence(platform: str) -> AsyncGenerator[BotToFollow | None]:
    assert platform == "telegram"
    yield OWED
    yield None


async def _lines(request: MagicMock, stopping: asyncio.Event | None = None) -> list[str]:
    with (
        patch(f"{MODULE}.conversations_to_follow", _owed_then_silence),
        patch(f"{MODULE}.shutdown_requested", return_value=stopping or asyncio.Event()),
    ):
        response = await stream_conversations_to_follow(request, ConversationSource.TELEGRAM)
        assert response.media_type == "text/event-stream"
        # A proxy that buffers would hold a message back until the next one.
        assert response.headers["X-Accel-Buffering"] == "no"
        assert response.headers["Cache-Control"] == "no-cache"
        return [str(line) async for line in response.body_iterator]


async def test_a_bot_reads_what_it_owes_as_events_and_silence_as_comments() -> None:
    owed, keepalive = await _lines(_request(key_valid=True))

    assert owed.startswith("data: ") and owed.endswith("\n\n")
    assert json.loads(owed.removeprefix("data: ")) == OWED.model_dump(mode="json")
    assert keepalive == ": keepalive\n\n"


async def test_the_stream_ends_once_the_bot_is_gone() -> None:
    assert len(await _lines(_request(key_valid=True, disconnected=[False, True]))) == 1


async def test_a_caller_without_the_bot_key_is_refused_before_anything_is_read() -> None:
    read = MagicMock()
    with patch(f"{MODULE}.conversations_to_follow", read), pytest.raises(HTTPException) as refused:
        await stream_conversations_to_follow(_request(key_valid=False), ConversationSource.TELEGRAM)

    assert refused.value.status_code == 401
    read.assert_not_called()
