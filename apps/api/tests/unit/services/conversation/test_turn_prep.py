"""Turn prep: the work a turn starts at request arrival so it overlaps ingress."""

import asyncio
from unittest.mock import AsyncMock, patch

from app.services.conversation import turn_prep


async def test_prep_starts_the_embeddings_the_memory_and_knowledge_searches_wait_for() -> None:
    knowledge = AsyncMock()
    with (
        patch.object(turn_prep, "start_query_embedding") as memory,
        patch.object(turn_prep, "start_knowledge_search", knowledge),
    ):
        turn_prep.start_turn_prep("who am I dating")
        await asyncio.sleep(0)

    memory.assert_called_once_with("who am I dating")
    knowledge.assert_awaited_once_with("who am I dating")
