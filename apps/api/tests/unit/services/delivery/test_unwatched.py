"""Who is reached about a wait in a conversation no GAIA client follows."""

from unittest.mock import AsyncMock, patch

import pytest

from app.constants.chat import ConversationSource
from app.services.delivery.unwatched import is_unwatched

MODULE = "app.services.delivery.unwatched"


@pytest.mark.parametrize(
    ("source", "unwatched"),
    [
        (ConversationSource.MCP, True),
        (ConversationSource.BACKGROUND, True),
        (ConversationSource.WORKFLOW_SYSTEM, True),
        (ConversationSource.WEB, False),
        (ConversationSource.DESKTOP, False),
    ],
)
async def test_only_a_conversation_no_gaia_client_follows_is_unwatched(
    source: ConversationSource, unwatched: bool
) -> None:
    with patch(f"{MODULE}.conversation_repository.get_source", new=AsyncMock(return_value=source)):
        assert await is_unwatched("user-1", "conv-1") is unwatched
